"""Record a live stream into time-stamped segments (ADR 0027, L1).

FFmpeg **stream-copies** the live input into 10 s MPEG-TS segments, so recording
costs almost no CPU. Each finished segment is logged in ``live/segments.jsonl`` on one
continuous **stream timeline** (seconds from the first recorded frame) and its audio
is appended to ``live/audio.pcm`` (16 kHz mono s16le, exactly aligned with the
timeline: gaps are filled with silence), which later stages read like a VOD's audio.

A dropped connection ends one FFmpeg *run*. In URL mode the stream is resolved again
(live URLs expire) and a new run continues the same timeline after a gap of the
measured offline time. The session ends when the platform says the stream is over,
after ``live.reconnect_timeout_s`` offline, at the time limit, or on stop.
"""

from __future__ import annotations

import csv
import io
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from buckclips.config import Settings
from buckclips.ingest.errors import IngestError
from buckclips.live.resolve import LiveStream, resolve_live
from buckclips.media import FFmpegTools
from buckclips.models import Gap, LiveSession, SegmentRecord
from buckclips.pipeline import Workspace, write_model
from buckclips.pipeline.io import write_text_atomic

LIVE_DIR = "live"
SESSION_JSON = "live/session.json"
SEGMENTS_JSONL = "live/segments.jsonl"
AUDIO_PCM = "live/audio.pcm"
AUDIO_RATE = 16000
_POLL_S = 0.5
_BACKOFF_S = (2, 5, 10, 20, 30)

EventFn = Callable[[str, LiveSession], None]
ResolveFn = Callable[[str, Settings], LiveStream]


# yt-dlp errors that retrying won't fix: end the session with the reason at once.
_PERMANENT = ("format is not available", "not supported", "private", "region-locked",
              "subscriber-only", "hasn't started", "not a bot")  # fmt: skip


class _PermanentError(Exception):
    pass


@dataclass
class _Run:
    index: int
    proc: subprocess.Popen[bytes]
    list_path: Path
    started_wall: float
    offset: float  # stream time of this run's first frame
    base: float | None = None  # FFmpeg's time of this run's first segment
    lines_read: int = 0


def ffmpeg_input_args(source: str, mode: Literal["url", "rtmp"],
                      stream: LiveStream | None) -> list[str]:  # fmt: skip
    """Input options: reconnects and timeouts for URLs, a local listener for RTMP."""
    if mode == "rtmp":
        # -listen 1: OBS connects to us. The URL is always 127.0.0.1 (see recorder).
        return ["-listen", "1", "-i", source]
    assert stream is not None
    args: list[str] = []
    for url in (stream.media_url, stream.audio_url):
        if url is None:
            continue
        if url.startswith("http"):
            if stream.headers:
                args += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in stream.headers.items())]
            args += [
                # HTTP-level reconnects ride out short blips without ending the run.
                "-reconnect", "1", "-reconnect_streamed", "1",
                "-reconnect_on_network_error", "1", "-reconnect_delay_max", "5",
                # A stalled read ends the run after 15 s instead of hanging forever.
                "-rw_timeout", "15000000",
            ]  # fmt: skip
        args += ["-i", url]
    return args


def segment_output_args(seg_dir: Path, list_path: Path, segment_s: float,
                        start_number: int, separate_audio: bool = False) -> list[str]:  # fmt: skip
    audio = "1:a:0?" if separate_audio else "0:a:0?"
    return [
        # First video and audio stream, copied as is: no decoding, almost no CPU.
        "-map", "0:v:0?", "-map", audio, "-c", "copy",
        "-f", "segment", "-segment_time", f"{segment_s:g}", "-segment_format", "mpegts",
        "-segment_start_number", str(start_number),
        # +live: write each list entry as soon as its segment is closed.
        "-segment_list", str(list_path), "-segment_list_type", "csv",
        "-segment_list_flags", "+live",
        str(seg_dir / "%06d.ts"),
    ]  # fmt: skip


class Recorder:
    """Records one live session into a workspace.

    Args:
        ws: The session's workspace.
        settings: Effective settings (``live``, ``ingest`` for cookies/height).
        source: The live URL, or the RTMP URL to listen on.
        mode: ``"url"`` (YouTube/Twitch via yt-dlp) or ``"rtmp"`` (OBS).
        tools: Resolved FFmpeg.
        on_event: Called with ``(kind, session)``: ``segment``, ``reconnecting``,
            ``recording``, ``warning:<text>``, ``ended``.
        resolve: Live URL resolver (tests replace it).
        max_duration_s: Stop after this much stream time (None: until the end).
    """

    def __init__(
        self,
        ws: Workspace,
        settings: Settings,
        source: str,
        mode: Literal["url", "rtmp"],
        tools: FFmpegTools,
        *,
        on_event: EventFn | None = None,
        resolve: ResolveFn = resolve_live,
        max_duration_s: float | None = None,
    ) -> None:
        self.ws, self.settings, self.source, self.mode = ws, settings, source, mode
        self.tools = tools
        self.on_event = on_event or (lambda kind, s: None)
        self.resolve = resolve
        self.max_duration_s = max_duration_s
        self.seg_dir = ws.path(f"{LIVE_DIR}/segments")
        self.seg_dir.mkdir(parents=True, exist_ok=True)
        self.records: list[SegmentRecord] = []
        self.session = LiveSession.new(source=source, mode=mode, status="starting",
                                       started_at=datetime.now(UTC))  # fmt: skip
        self._audio = ws.path(AUDIO_PCM)
        self._audio.touch()

    # --- bookkeeping ------------------------------------------------------------

    def _save(self) -> None:
        write_model(self.ws.path(SESSION_JSON), self.session)

    def _emit(self, kind: str) -> None:
        self._save()
        self.on_event(kind, self.session)

    def _append_silence(self, seconds: float) -> None:
        n = max(0, round(seconds * AUDIO_RATE))
        if n:
            with self._audio.open("ab") as f:
                f.write(b"\x00\x00" * n)

    def _append_audio(self, seg: Path, seconds: float) -> None:
        """Append the segment's audio, padded or trimmed to exactly ``seconds``.

        Exact lengths keep sample ``i`` of ``audio.pcm`` at stream time ``i / 16000``,
        so later stages can cut the audio by stream time without any index.
        """
        proc = subprocess.run(
            [str(self.tools.ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error",
             "-i", str(seg), "-vn", "-ac", "1", "-ar", str(AUDIO_RATE), "-f", "s16le", "pipe:1"],
            capture_output=True, check=False,
        )  # fmt: skip
        want = round(seconds * AUDIO_RATE) * 2
        data = proc.stdout[:want] + b"\x00" * max(0, want - len(proc.stdout))
        with self._audio.open("ab") as f:
            f.write(data)

    def _enforce_disk_cap(self) -> None:
        cap = self.settings.live.max_disk_gb * 1024**3
        total = self.session.disk_bytes
        if total <= cap:
            return
        changed = False
        # Never the newest segment: it was just recorded and may be clipped next.
        for rec in self.records[:-1]:
            if total <= cap:
                break
            if rec.deleted:
                continue
            path = self.ws.path(rec.file)
            size = path.stat().st_size if path.exists() else 0
            path.unlink(missing_ok=True)
            rec.deleted = True
            total -= size
            changed = True
        if changed:
            self.session.disk_bytes = total
            lines = "".join(r.model_dump_json() + "\n" for r in self.records)
            write_text_atomic(self.ws.path(SEGMENTS_JSONL), lines)
            self.on_event(f"warning:disk cap {self.settings.live.max_disk_gb:g} GB reached; "
                          "the oldest segments were deleted", self.session)  # fmt: skip

    def _take_segments(self, run: _Run) -> None:
        """Turn new lines of the run's segment list into timeline records."""
        if not run.list_path.exists():
            return
        lines = run.list_path.read_text().splitlines()
        new = lines[run.lines_read :]
        run.lines_read = len(lines)
        for row in csv.reader(io.StringIO("\n".join(new))):
            if len(row) < 3:
                continue
            name, start, end = row[0], float(row[1]), float(row[2])
            if run.base is None:
                run.base = start
            if self.session.wall_start is None:
                # The segment was just closed, so its end is "now" on the wall clock.
                self.session.wall_start = round(time.time() - (end - start), 3)
            t0 = run.offset + (start - run.base)
            t1 = run.offset + (end - run.base)
            path = self.seg_dir / Path(name).name
            rec = SegmentRecord(index=len(self.records), file=f"{LIVE_DIR}/segments/{path.name}",
                                start=round(t0, 3), end=round(t1, 3), run=run.index)  # fmt: skip
            # Keep the audio timeline exactly continuous: a tiny overlap or hole
            # between segments (container rounding) is absorbed here.
            self._append_audio(path, max(0.0, rec.end - self.session.recorded_s))
            self.records.append(rec)
            with self.ws.path(SEGMENTS_JSONL).open("a") as f:
                f.write(rec.model_dump_json() + "\n")
            self.session.recorded_s = rec.end
            self.session.segments = len(self.records)
            self.session.disk_bytes += path.stat().st_size if path.exists() else 0
            self._enforce_disk_cap()
            self._emit("segment")

    # --- running ----------------------------------------------------------------

    def _start_run(self, stream: LiveStream | None, offset: float) -> _Run:
        index = self.session.runs
        separate = stream is not None and stream.audio_url is not None
        list_path = self.ws.path(f"{LIVE_DIR}/run{index:03d}.csv")
        cmd = [
            str(self.tools.ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
            *ffmpeg_input_args(self.source, self.mode, stream),
            *segment_output_args(self.seg_dir, list_path, self.settings.live.segment_s,
                                 len(self.records), separate_audio=separate),
        ]  # fmt: skip
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE)  # fmt: skip
        self.session.runs += 1
        return _Run(index=index, proc=proc, list_path=list_path, started_wall=time.monotonic(),
                    offset=offset)  # fmt: skip

    def _stop_run(self, run: _Run) -> None:
        if run.proc.poll() is not None:
            return
        # SIGINT makes FFmpeg close the current segment and list cleanly.
        if sys.platform == "win32":
            run.proc.terminate()
        else:
            run.proc.send_signal(signal.SIGINT)
        try:
            run.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            run.proc.kill()
            run.proc.wait()

    def _resolve(self) -> LiveStream | None:
        """Resolve the URL: the stream, or None if it has ended. Raises IngestError
        for transient problems (network), which the caller treats as offline."""
        try:
            stream = self.resolve(self.source, self.settings)
        except IngestError as exc:
            if "isn't a live stream" in exc.message or "has ended" in exc.message:
                return None
            if any(p in exc.message.lower() for p in _PERMANENT):
                raise _PermanentError(exc.message) from exc
            raise
        if not self.session.title:
            self.session.title = stream.title
            self.session.channel = stream.channel
            self.session.platform = stream.platform
        return stream

    def run(self, stop: threading.Event) -> LiveSession:
        """Record until the stream ends, the time limit, or ``stop`` is set."""
        offline_since: float | None = None
        last_run_end_wall: float | None = None
        last_warning: str | None = None
        attempt = 0
        self._emit("starting")
        while not stop.is_set():
            stream: LiveStream | None = None
            if self.mode == "url":
                try:
                    stream = self._resolve()
                except _PermanentError as exc:
                    self.session.end_reason = f"can't record: {exc}"
                    self.session.status = "failed"
                    break
                except IngestError as exc:
                    if exc.message != last_warning:  # once per kind of problem, not per retry
                        self.on_event(f"warning:{exc.message}", self.session)
                        last_warning = exc.message
                    stream = None
                    if offline_since is None:
                        offline_since = time.monotonic()
                else:
                    if stream is None:
                        self.session.end_reason = "the stream ended"
                        break
            if self.mode == "url" and stream is None:
                if time.monotonic() - (offline_since or time.monotonic()) > \
                        self.settings.live.reconnect_timeout_s:  # fmt: skip
                    self.session.end_reason = "the stream was unreachable for too long"
                    break
                self.session.status = "reconnecting"
                self._emit("reconnecting")
                stop.wait(_BACKOFF_S[min(attempt, len(_BACKOFF_S) - 1)])
                attempt += 1
                continue

            # A reconnect continues the timeline after the time we were offline.
            gap = 0.0
            if last_run_end_wall is not None:
                gap = max(0.0, time.monotonic() - last_run_end_wall)
            offset = self.session.recorded_s + gap
            if gap > 0.5:
                self.session.gaps.append(Gap(start=self.session.recorded_s, end=offset,
                                             reason="reconnect"))  # fmt: skip
                self._append_silence(gap)
                self.session.recorded_s = offset
            last_warning = None
            run = self._start_run(stream, offset)
            self.session.status = "recording"
            self._emit("recording")
            while run.proc.poll() is None and not stop.is_set():
                stop.wait(_POLL_S)
                self._take_segments(run)
                if self.max_duration_s is not None and \
                        self.session.recorded_s >= self.max_duration_s:  # fmt: skip
                    self.session.end_reason = "time limit reached"
                    stop.set()
            self._stop_run(run)
            self._take_segments(run)
            last_run_end_wall = time.monotonic()
            if stop.is_set():
                break
            if self.mode == "rtmp":
                self.session.end_reason = "OBS stopped streaming"
                break
            err = run.proc.stderr.read().decode(errors="replace") if run.proc.stderr else ""
            if err.strip():
                self.on_event(f"warning:connection lost: {err.strip().splitlines()[-1]}",
                              self.session)  # fmt: skip
            now = time.monotonic()
            if run.lines_read:  # it recorded something: offline starts now
                offline_since, attempt = now, 0
            elif offline_since is None:
                offline_since = now
            if now - offline_since > self.settings.live.reconnect_timeout_s:
                self.session.end_reason = "the stream was unreachable for too long"
                break
            self.session.status = "reconnecting"
            self._emit("reconnecting")
            if not run.lines_read:
                # FFmpeg failed straight away (e.g. 403): don't hammer the platform.
                stop.wait(_BACKOFF_S[min(attempt, len(_BACKOFF_S) - 1)])
                attempt += 1

        if self.session.status != "failed":
            self.session.status = "stopped" if stop.is_set() and not self.session.end_reason \
                else "ended"  # fmt: skip
        if self.session.end_reason is None:
            self.session.end_reason = "stopped by you"
        self.session.ended_at = datetime.now(UTC)
        self._emit("ended")
        return self.session


def rtmp_url(port: int) -> str:
    """The OBS-mode address. Always loopback: never exposed on the network."""
    return f"rtmp://127.0.0.1:{port}/live/stream"


__all__ = ["AUDIO_PCM", "AUDIO_RATE", "SEGMENTS_JSONL", "SESSION_JSON", "Recorder", "rtmp_url"]
