"""Clip while recording (ADR 0027, L3): fast drafts and smart windows.

Three threads, so nothing slow holds up anything fast:

- the **watcher** (every 2 s, light): reads the newest audio and chat, asks the
  :class:`~buckclips.live.fastpath.SpikeDetector` for moments, and schedules a draft
  once the seconds after a moment are recorded; schedules a smart window every
  ``live.window_minutes`` of stream.
- a **draft worker** and a **window worker** (heavy): each cuts its stretch into a
  sub-project and runs the normal stages on it (``buckclips.live.windows``). They
  share the speech model one chunk at a time (the transcribe stage's lock), so a
  draft never waits for a whole window.

Drafts skip detection (the spike chose the moment). Smart windows run the full
pipeline with AI ranking under a share of ``live.max_usd_per_hour``. When a window
covers a draft's moment, the draft is marked **confirmed** if the AI picked an
overlapping clip, else **dropped**; nothing is deleted. Overlapping windows can pick
the same moment twice; the second is marked dropped as a duplicate.

Everything is recorded in ``live/clips.json``.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import queue
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal

import numpy as np

from buckclips.config import Settings
from buckclips.layout.stage import parse_facecam_arg
from buckclips.live.fastpath import Moment, SpikeDetector, chat_counts, loudness_db
from buckclips.live.recorder import AUDIO_PCM, AUDIO_RATE, SESSION_JSON
from buckclips.live.windows import (
    Stretch,
    cut_stretch,
    draft_selection,
    import_chat,
    project_settings,
    set_facecam,
    span_selection,
    write_selection,
)
from buckclips.media import FFmpegTools
from buckclips.models import (
    Box,
    EditPlan,
    FacecamInfo,
    LiveClip,
    LiveClips,
    LiveSession,
    Packages,
    PlanIndex,
    RenderedClips,
)
from buckclips.pipeline import Stage, Workspace, read_model, run_pipeline, write_model
from buckclips.providers import CostMeter

CLIPS_JSON = "live/clips.json"
REQUESTS_DIR = "live/requests"
CHAT_RAW = "live/chat_raw.jsonl"
_TICK_S = 2.0
_DRAFT_PAD_S = 2.0  # cut a little extra around a draft; the plan trims exactly
_FINAL_WINDOW_MIN_S = 20.0

ClipFn = Callable[[LiveClip], None]
WarnFn = Callable[[str], None]


@dataclass(order=True)
class _Job:
    priority: int  # 0 drafts, 1 windows
    seq: int
    kind: Literal["draft", "window", "manual"] = field(compare=False)
    start: float = field(compare=False)
    end: float = field(compare=False)
    moment: Moment | None = field(default=None, compare=False)


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _settle(draft: LiveClip, kept: list[tuple[float, float]]) -> None:
    """Confirm a draft that a reviewed window's final overlaps, otherwise drop it."""
    hit = any(_overlap(draft.start, draft.end, s, e) > 0.3 * (draft.end - draft.start)
              for s, e in kept)  # fmt: skip
    draft.status = "confirmed" if hit else "dropped"
    draft.note = None if hit else "the AI review of this stretch didn't pick it"


class LiveClipper:
    """Makes clips from a live session while it records.

    Args:
        ws: The live session's workspace.
        settings: Effective settings (``live`` section).
        tools: Resolved FFmpeg.
        on_clip: Called when a clip is ready (or its status changes).
        warn: Called with problems worth showing (a failed job, budget reached).
        facecam: The facecam as fractions ("0.75,0,0.25,0.3") or "none", set by the
            user; None to detect it in the first window. A dark or hard-to-see cam
            can be missed by detection.

    Raises:
        ValueError: ``facecam`` can't be parsed.
    """

    def __init__(self, ws: Workspace, settings: Settings, tools: FFmpegTools,
                 on_clip: ClipFn | None = None, warn: WarnFn | None = None,
                 facecam: str | None = None) -> None:  # fmt: skip
        self.ws, self.settings, self.tools = ws, settings, tools
        self.cfg = settings.live
        self.on_clip = on_clip or (lambda c: None)
        self.warn = warn or (lambda m: None)
        self.detector = SpikeDetector(self.cfg.trigger_audio_z, self.cfg.trigger_chat_z,
                                      self.cfg.cooldown_s)  # fmt: skip
        path = ws.path(CLIPS_JSON)
        self.clips = read_model(path, LiveClips) if path.exists() else LiveClips.new()
        self._lock = threading.Lock()
        # Separate queues and workers: a window (minutes of work) must never hold up a
        # draft (the point of a draft is arriving fast). They share the speech model
        # through the transcribe stage's lock, one chunk at a time.
        self._drafts_q: queue.Queue[_Job] = queue.Queue()
        self._windows_q: queue.Queue[_Job] = queue.Queue()
        self._seq = itertools.count()
        self._pending: list[Moment] = []  # moments waiting for their "after" seconds
        # Windows already reviewed: (start, end, spans of the finals it kept). A draft
        # that finishes rendering after its window was reviewed is settled from these.
        self._reviewed: list[tuple[float, float, list[tuple[float, float]]]] = []
        self._requests: list[float] = []  # "clip that!" lengths, from any thread
        self._manual = sum(1 for c in self.clips.clips if c.kind == "manual")
        self._drafts = sum(1 for c in self.clips.clips if c.kind == "draft")
        self._window_end = self.clips.windows_done * self.cfg.window_minutes * 60
        self._facecam: Box | None = None
        self._facecam_known = False
        if facecam and facecam.strip().lower() != "auto":
            data = parse_facecam_arg(facecam)
            self._facecam = Box(**data["box"]) if "box" in data else None  # type: ignore[arg-type]
            self._facecam_known = True
        # Incremental readers: audio loudness per second, chat times.
        self._audio_pos = 0
        self._loud: list[float] = []
        self._chat_pos = 0
        self._chat_walls: list[float] = []

    # --- bookkeeping ------------------------------------------------------------

    def _save(self) -> None:
        with self._lock:
            write_model(self.ws.path(CLIPS_JSON), self.clips)

    def _add(self, clip: LiveClip) -> None:
        with self._lock:
            self.clips.clips.append(clip)
            if clip.kind == "draft":
                # Its window may have been reviewed while it was still rendering.
                for start, end, kept in self._reviewed:
                    if start <= clip.start and clip.end <= end:
                        _settle(clip, kept)
                        break
        self._save()
        self.on_clip(clip)

    def _session(self) -> LiveSession | None:
        path = self.ws.path(SESSION_JSON)
        return read_model(path, LiveSession) if path.exists() else None

    # --- the watcher --------------------------------------------------------------

    def _read_new_audio(self) -> None:
        path = self.ws.path(AUDIO_PCM)
        if not path.exists():
            return
        size = path.stat().st_size
        whole = (size // (AUDIO_RATE * 2)) * AUDIO_RATE * 2  # complete seconds only
        if whole <= self._audio_pos:
            return
        with path.open("rb") as f:
            f.seek(self._audio_pos)
            data = f.read(whole - self._audio_pos)
        self._audio_pos = whole
        samples = np.frombuffer(data, dtype="<i2")
        self._loud.extend(float(v) for v in loudness_db(samples, AUDIO_RATE))

    def _read_new_chat(self) -> None:
        path = self.ws.path(CHAT_RAW)
        if not path.exists():
            return
        with path.open("rb") as f:
            f.seek(self._chat_pos)
            data = f.read()
        complete = data[: data.rfind(b"\n") + 1]
        self._chat_pos += len(complete)
        for line in complete.splitlines():
            try:
                self._chat_walls.append(float(json.loads(line)["wall"]))
            except (ValueError, KeyError):
                continue

    def tick(self) -> None:
        """One watcher step: new spikes, ready drafts, due windows."""
        session = self._session()
        if session is None or session.recorded_s <= 0:
            return
        self._read_new_audio()
        self._read_new_chat()
        recorded = session.recorded_s
        self._take_requests(recorded)
        seg = self.cfg.segment_s
        if self.cfg.fast_path and self._loud:
            loud = np.array(self._loud)
            chat = None
            if session.wall_start is not None and self._chat_walls:
                chat = chat_counts([w - session.wall_start for w in self._chat_walls], len(loud))
            self._pending.extend(self.detector.scan(loud, chat))
        for m in list(self._pending):
            # Wait for the seconds after the moment, plus one segment to be closed.
            if recorded >= m.t + self.cfg.draft_after_s + seg:
                self._pending.remove(m)
                self._schedule("draft", m.t - self.cfg.draft_before_s - _DRAFT_PAD_S,
                               m.t + self.cfg.draft_after_s + _DRAFT_PAD_S, m)  # fmt: skip
        window_s = self.cfg.window_minutes * 60
        while recorded >= self._window_end + window_s:
            start = max(0.0, self._window_end - self.cfg.overlap_s)
            self._window_end += window_s
            self._schedule("window", start, self._window_end)

    def _take_requests(self, recorded: float) -> None:
        # Requests from another terminal (`buckclips clip`) arrive as files, so this
        # process stays the only writer of the session's clips.
        req_dir = self.ws.path(REQUESTS_DIR)
        if req_dir.exists():
            for f in sorted(req_dir.glob("*.json")):
                with contextlib.suppress(ValueError, KeyError, OSError):
                    self.request_clip(float(json.loads(f.read_text())["seconds"]))
                f.unlink(missing_ok=True)
        with self._lock:
            todo, self._requests = self._requests, []
        for seconds in todo:
            self._schedule("manual", max(0.0, recorded - seconds), recorded)

    def _schedule(self, kind: Literal["draft", "window", "manual"], start: float,
                  end: float, moment: Moment | None = None) -> None:  # fmt: skip
        job = _Job(0 if kind == "draft" else 1, next(self._seq), kind, max(0.0, start), end,
                   moment)  # fmt: skip
        (self._windows_q if kind == "window" else self._drafts_q).put(job)

    def clip_now(self, seconds: float) -> LiveClip | None:
        """Make a manual clip of the last ``seconds`` right here (no running session)."""
        session = self._session()
        if session is None or session.recorded_s <= 0:
            return None
        before = len(self.clips.clips)
        end = session.recorded_s
        self._do_short(_Job(0, next(self._seq), "manual", max(0.0, end - seconds), end))
        return self.clips.clips[-1] if len(self.clips.clips) > before else None

    def request_clip(self, seconds: float) -> None:
        """'Clip that!': the last ``seconds`` of what's recorded, as soon as possible."""
        with self._lock:
            self._requests.append(seconds)

    # --- the worker ---------------------------------------------------------------

    def _budget(self, seconds: float) -> float:
        """This job's share of the per-hour AI cap."""
        return max(0.0, self.cfg.max_usd_per_hour * seconds / 3600)

    def _run_project(self, stretch: Stretch, settings: Settings, stages: Sequence[Stage]) -> float:
        meter = CostMeter(settings, stretch.project.path("llm_calls.jsonl"))
        run_pipeline(stretch.project, settings, stages, resources={"cost_meter": meter})
        with self._lock:
            self.clips.spent_usd = round(self.clips.spent_usd + meter.spent_usd, 6)
        return meter.spent_usd

    def _clip_entries(self, stretch: Stretch) -> list[tuple[str, float, float, str, str | None]]:
        """``(clip id, stream start, stream end, video path, title)`` per rendered clip."""
        p = stretch.project
        if not p.path("clips/index.json").exists():
            return []
        rendered = read_model(p.path("clips/index.json"), RenderedClips)
        index = {e.id: e for e in read_model(p.path("plans/index.json"), PlanIndex).plans}
        titles = {}
        if p.path("package.json").exists():
            titles = {c.id: c.title for c in read_model(p.path("package.json"), Packages).clips}
        out = []
        for c in rendered.clips:
            plan = read_model(p.path(index[c.id].path), EditPlan)
            span = plan.span
            video = p.path(c.path).resolve().relative_to(self.ws.root).as_posix()
            out.append((c.id, stretch.to_stream(span.start), stretch.to_stream(span.end),
                        video, titles.get(c.id)))  # fmt: skip
        return out

    def _rel(self, stretch: Stretch) -> str:
        return stretch.project.root.relative_to(self.ws.root).as_posix()

    def _do_short(self, job: _Job) -> None:
        """A draft (from a spike) or a manual clip: one clip, no detection."""
        from buckclips.ingest import INGEST_STAGES
        from buckclips.ingest.ranges import RANGES
        from buckclips.layout import LAYOUT
        from buckclips.package import PACKAGE
        from buckclips.render import PLAN, RENDER
        from buckclips.transcribe import TRANSCRIBE

        if job.kind == "manual":
            self._manual += 1
            clip_id, kind, trigger = f"m{self._manual:03d}", "manual", "manual"
        else:
            assert job.moment is not None
            self._drafts += 1
            clip_id, kind, trigger = f"d{self._drafts:03d}", "draft", job.moment.trigger
        stretch = cut_stretch(self.ws, self.tools, clip_id, job.start, job.end)
        if stretch is None:
            return
        set_facecam(stretch, self._facecam, self._facecam_known)
        import_chat(self.ws, stretch)
        if job.moment is not None:
            selection = draft_selection(stretch, job.moment.t, self.cfg.draft_before_s,
                                        self.cfg.draft_after_s, job.moment.trigger,
                                        job.moment.z)  # fmt: skip
        else:
            selection = span_selection(stretch, job.start, job.end, "clipped on request")
        write_selection(stretch, selection)
        settings = project_settings(self.settings, quality=self.cfg.quality, clips=1,
                                    budget_usd=self._budget(60))  # fmt: skip
        self._run_project(stretch, settings, [*INGEST_STAGES, TRANSCRIBE, LAYOUT, PLAN, RANGES,
                                              RENDER, PACKAGE])  # fmt: skip
        for _cid, s, e, video, title in self._clip_entries(stretch):
            self._add(LiveClip(id=clip_id, kind=kind, start=round(s, 2), end=round(e, 2),
                               trigger=trigger, project=self._rel(stretch), video=video,
                               title=title, status="ready"))  # fmt: skip

    def _do_window(self, job: _Job) -> None:
        from buckclips.pipeline.stages import default_stages

        with self._lock:
            self.clips.windows_done += 1
            n = self.clips.windows_done
        stretch = cut_stretch(self.ws, self.tools, f"w{n:03d}", job.start, job.end)
        if stretch is None:
            return
        set_facecam(stretch, self._facecam, self._facecam_known)
        import_chat(self.ws, stretch)
        settings = project_settings(self.settings, quality=self.cfg.quality,
                                    clips=self.cfg.clips_per_window,
                                    budget_usd=self._budget(job.end - job.start))  # fmt: skip
        self._run_project(stretch, settings, list(default_stages()))
        cam_path = stretch.project.path("facecam.json")
        if not self._facecam_known and cam_path.exists():
            cam = read_model(cam_path, FacecamInfo)
            if cam.found and cam.box is not None and cam.confidence >= 0.6:
                self._facecam, self._facecam_known = cam.box, True  # drafts use it from now
        finals = []
        for cid, s, e, video, title in self._clip_entries(stretch):
            dup = any(c.kind == "final" and c.status != "dropped"
                      and _overlap(s, e, c.start, c.end) > 0.5 * (e - s)
                      for c in self.clips.clips)  # fmt: skip
            clip = LiveClip(id=f"w{n:03d}-{cid}", kind="final", start=round(s, 2), end=round(e, 2),
                            trigger="window", project=self._rel(stretch), video=video,
                            title=title, status="dropped" if dup else "ready",
                            note="same moment as an earlier clip" if dup else None)  # fmt: skip
            finals.append(clip)
            self._add(clip)
        # Drafts whose moment this window covered: confirmed by an overlapping final,
        # otherwise the AI review passed on them.
        kept = [(f.start, f.end) for f in finals if f.status == "ready"]
        changed = []
        with self._lock:
            self._reviewed.append((job.start, job.end, kept))
            for d in self.clips.clips:
                if d.kind != "draft" or d.status != "ready":
                    continue
                if not (job.start <= d.start and d.end <= job.end):
                    continue
                _settle(d, kept)
                changed.append(d)
        self._save()
        for d in changed:
            self.on_clip(d)

    def _work(self, jobs: queue.Queue[_Job], stop: threading.Event,
              drain: threading.Event) -> None:  # fmt: skip
        while True:
            try:
                job = jobs.get(timeout=0.5)
            except queue.Empty:
                if stop.is_set() and (drain.is_set() or jobs.empty()):
                    return
                continue
            if stop.is_set() and not drain.is_set():
                return  # stop without finishing queued work
            try:
                if job.kind == "window":
                    self._do_window(job)
                else:
                    self._do_short(job)
            except Exception as exc:  # one bad stretch must not end the session
                self.warn(f"{job.kind} {job.start:.0f}-{job.end:.0f}s failed: {exc}")

    # --- running ----------------------------------------------------------------

    def run(self, recording_done: threading.Event, stop: threading.Event) -> None:
        """Watch and clip until the recording is done, then finish queued work.

        ``stop`` aborts at once (queued jobs are skipped); otherwise, when
        ``recording_done`` is set, the last moments and a final window over the
        remaining stream are processed before returning.
        """
        drain = threading.Event()
        worker_stop = threading.Event()
        workers = [
            threading.Thread(
                target=self._work, args=(q, worker_stop, drain), name=name, daemon=True
            )
            for q, name in ((self._drafts_q, "live-drafts"), (self._windows_q, "live-windows"))
        ]
        for w in workers:
            w.start()
        while not recording_done.is_set() and not stop.is_set():
            try:
                self.tick()
            except Exception as exc:  # the watcher must keep going
                self.warn(f"clip watcher: {exc}")
            stop.wait(_TICK_S)
        if not stop.is_set():
            self.tick()
            session = self._session()
            recorded = session.recorded_s if session else 0.0
            for m in self._pending:  # moments near the end: use what was recorded
                self._schedule("draft", m.t - self.cfg.draft_before_s - _DRAFT_PAD_S, recorded, m)
            self._pending.clear()
            # Review the rest of the stream too, so every draft is confirmed or dropped
            # (a 60 s minimum left a draft near the end unreviewed in testing).
            if recorded - self._window_end >= _FINAL_WINDOW_MIN_S:
                self._schedule("window", max(0.0, self._window_end - self.cfg.overlap_s),
                               recorded)  # fmt: skip
                self._window_end = recorded
            drain.set()
        worker_stop.set()
        for w in workers:
            w.join()
