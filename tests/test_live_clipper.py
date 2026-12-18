from __future__ import annotations

import shutil
import threading
from pathlib import Path

import numpy as np
import pytest

import buckclips.transcribe.backends as backends_mod
from buckclips.config import Settings, TranscribeSettings, load_settings
from buckclips.ingest.errors import IngestError
from buckclips.live import LiveStream, Recorder
from buckclips.live.chat import CHAT_RAW, ChatSink
from buckclips.live.clipper import CLIPS_JSON, REQUESTS_DIR, LiveClipper
from buckclips.live.fastpath import SpikeDetector
from buckclips.media import find_tools, probe_media
from buckclips.models import LiveClip, LiveClips, LiveSession, Manifest, Transcript
from buckclips.pipeline import Workspace, read_model
from buckclips.testing.synth import SynthSpec, make_stream
from buckclips.transcribe.backends import ChunkResult


def test_scan_finds_a_spike_the_caller_was_late_for() -> None:
    rng = np.random.default_rng(1)
    loud = -30 + rng.normal(0, 1.0, 200)
    loud[100:103] = -10
    det = SpikeDetector(3.5, 3.0, 45)
    # One late call after 200 s still finds the moment at 100 s, once.
    moments = det.scan(loud, None)
    assert len(moments) == 1 and 99 <= moments[0].t <= 103 and moments[0].trigger == "audio"
    assert det.scan(loud, None) == []  # already looked at


def test_chat_spike_on_a_quiet_channel_needs_more_than_a_few_messages() -> None:
    loud = np.full(200, -30.0)
    quiet = np.zeros(200)
    quiet[::20] = 1  # one message every 20 s
    bump = quiet.copy()
    bump[150:155] += 1  # five more messages: not a spike for a human, nor for us
    assert SpikeDetector(3.5, 3.0, 45).scan(loud, bump) == []
    burst = quiet.copy()
    burst[150:160] += 4  # forty messages in ten seconds: a spike
    (m,) = SpikeDetector(3.5, 3.0, 45).scan(loud, burst)
    assert m.trigger == "chat" and 135 <= m.t <= 150


class _SilentBackend:
    """Transcription stand-in: no speech, no model download."""

    name = "fake"
    model = "fake"

    def __init__(self, settings: TranscribeSettings) -> None:
        pass

    def transcribe(self, audio: np.ndarray, language: str | None) -> ChunkResult:
        return ChunkResult("en", [])


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setitem(backends_mod.BUILTIN, "fake", _SilentBackend)
    return load_settings(
        overrides={
            "paths": {"workspace_root": str(tmp_path / "p"), "cache_dir": str(tmp_path)},
            "transcribe": {"backend": "fake"},
            "render": {"encoder": "libx264"},
            "live": {"segment_s": 4, "window_minutes": 1.0, "overlap_s": 20,
                     "clips_per_window": 1},
        },
        user_config=tmp_path / "x", environ={}, load_dotenv_file=False,
    )  # fmt: skip


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_live_session_gets_a_draft_then_a_confirming_final(
    tmp_path: Path, settings: Settings
) -> None:
    tools = find_tools()
    spec = SynthSpec(duration=100, bursts=((70.0, 73.0),), width=320, height=180, facecam=False)
    video = make_stream(tools, tmp_path / "s.mp4", spec)
    ws = Workspace.open_or_create(tmp_path / "session", source="https://twitch.tv/x")
    script: list[object] = [LiveStream(media_url=str(video)), IngestError("isn't a live stream")]

    def resolve(url: str, s: Settings) -> LiveStream:
        item = script.pop(0)
        if isinstance(item, Exception):
            raise item
        assert isinstance(item, LiveStream)
        return item

    session = Recorder(ws, settings, "https://twitch.tv/x", "url", tools,
                       resolve=resolve).run(threading.Event())  # fmt: skip
    assert session.recorded_s == pytest.approx(100, abs=1) and session.wall_start is not None
    # Chat: a slow trickle, then the room reacts a few seconds after the burst.
    sink = ChatSink(ws.path(CHAT_RAW))
    rng = np.random.default_rng(3)
    for t in np.sort(rng.uniform(0, 100, 40)):
        sink.add(session.wall_start + float(t), f"v{int(t)}", "gg", [])
    for i in range(45):
        sink.add(session.wall_start + 74 + i * 0.15, f"hype{i}", "KEKW KEKW", ["KEKW"])

    # "Clip that!" from another terminal: a request file the session picks up.
    req = ws.path(REQUESTS_DIR)
    req.mkdir(parents=True)
    (req / "1.json").write_text('{"seconds": 20}')

    events = []
    clipper = LiveClipper(ws, settings, tools, on_clip=lambda c: events.append((c.id, c.status)))
    done = threading.Event()
    done.set()  # the recording is finished: process everything, then return
    clipper.run(done, threading.Event())

    clips = read_model(ws.path(CLIPS_JSON), LiveClips)
    drafts = [c for c in clips.clips if c.kind == "draft"]
    finals = [c for c in clips.clips if c.kind == "final"]
    assert drafts, events
    burst = [d for d in drafts if d.start <= 71 <= d.end]
    assert burst, drafts  # a draft contains the burst
    assert burst[0].trigger in ("audio", "chat")
    assert clips.windows_done == 2  # the 1-minute window and the final 40 s
    assert any(f.start <= 71 <= f.end and f.status == "ready" for f in finals), finals
    assert burst[0].status == "confirmed"  # the smart window picked the same moment
    for c in [*drafts, *finals]:
        if c.status in ("ready", "confirmed"):
            info = probe_media(tools, ws.path(c.video or "missing"))
            assert info.video is not None and (info.video.width, info.video.height) == (180, 320)
    assert read_model(ws.path("live/session.json"), LiveSession).segments > 0

    manual = [c for c in clips.clips if c.kind == "manual"]
    assert len(manual) == 1 and manual[0].status == "ready"  # never dropped by a window
    assert manual[0].end == pytest.approx(session.recorded_s, abs=0.5)
    assert manual[0].end - manual[0].start == pytest.approx(20, abs=0.5)
    assert not list(req.glob("*.json"))  # the request was consumed

    # After the stream: `buckclips clip` makes it directly.
    later = LiveClipper(ws, settings, tools).clip_now(30)
    assert later is not None and later.id == "m002" and later.video
    assert probe_media(tools, ws.path(later.video)).duration == pytest.approx(30, abs=0.6)

    # The end-of-stream best-of pass: one normal project over the whole recording,
    # reusing the windows' transcripts.
    from buckclips.live.bestof import build_best_of
    from buckclips.models import RenderedClips

    best = build_best_of(ws, settings, tools)
    assert best is not None and best.root == ws.path("live/projects/best").resolve()
    stages = read_model(best.manifest_path, Manifest).stages
    assert "transcribe" not in stages and stages["render"].status.value == "done"
    rendered = read_model(best.path("clips/index.json"), RenderedClips)
    assert rendered.clips and best.path("gallery.html").exists()
    assert read_model(best.path("transcript.json"), Transcript).backend == "fake"  # stitched

    # One page for the whole live session: your clips, AI picks, drafts, best-of link.
    import re

    from buckclips.package import build_live_gallery

    page = Path(build_live_gallery(ws) or "").read_text()
    assert "Your clips" in page and "AI picks" in page and "Drafts (from spikes)" in page
    assert "you clipped it" in page and "best of the stream" in page
    videos = re.findall(r'<video[^>]* src="([^"]+)"', page)
    assert videos and all(ws.path(v).exists() for v in videos)  # paths work from the session


def test_stretch_maps_file_and_stream_time_across_a_gap(tmp_path: Path) -> None:
    """A reconnect inside a stretch: file time keeps going, stream time jumps the gap."""
    from buckclips.live.windows import Stretch

    ws = Workspace.open_or_create(tmp_path / "p")
    # Pieces: stream 100-110 and 110-120, then a 30 s gap, then 150-160.
    s = Stretch(project=ws, file=tmp_path / "x.mp4", offset=100, end=160,
                pieces=((0, 100, 10), (10, 110, 10), (20, 150, 10)))  # fmt: skip
    assert s.to_file(105) == 5 and s.to_file(155) == 25
    assert s.to_file(130) is None  # nothing was recorded then
    assert s.to_stream(5) == 105 and s.to_stream(25) == 155  # not 125: the gap counts
    s.save()
    from buckclips.live.windows import load_stretch

    assert load_stretch(ws).to_stream(25) == 155


Pieces = tuple[tuple[float, float, float], ...]


def _window(root: Path, name: str, offset: float, end: float, pieces: Pieces,
            lines: list[tuple[float, str]]) -> None:  # fmt: skip
    from buckclips.live.windows import Stretch
    from buckclips.models import Segment, Transcript, Word
    from buckclips.pipeline import write_model

    ws = Workspace.open_or_create(root / name)
    Stretch(project=ws, file=root / name / "stretch.mp4", offset=offset, end=end,
            pieces=pieces).save()  # fmt: skip
    segs = [Segment(start=t, end=t + 1, text=txt, words=[Word(start=t, end=t + 1, text=txt)])
            for t, txt in lines]  # fmt: skip
    t = Transcript.new(backend="b", model="m", duration=end, language="en", segments=segs)
    write_model(ws.path("transcript.json"), t)


def test_window_transcripts_are_stitched_without_duplicates(tmp_path: Path) -> None:
    from buckclips.live.bestof import stitch_transcript, window_projects
    from buckclips.live.windows import Stretch

    session = Workspace.open_or_create(tmp_path / "s")
    root = session.path("live/projects")
    # Window 1: stream 0-60. Window 2: stream 40-100 (20 s overlap), with a 10 s
    # reconnect gap at stream 70-80 inside it.
    _window(root, "w001", 0, 60, ((0, 0, 60),), [(10, "one"), (50, "overlap")])
    _window(root, "w002", 40, 100, ((0, 40, 30), (30, 80, 20)),
            [(10, "overlap again"), (25, "two"), (35, "after the gap")])  # fmt: skip
    best = Stretch(project=Workspace.open_or_create(root / "best"), file=root / "best" / "x",
                   offset=0, end=100, pieces=((0, 0, 70), (70, 80, 20)))  # fmt: skip
    t = stitch_transcript(window_projects(session), best)
    assert t is not None
    texts = [(s.start, s.text) for s in t.segments]
    # "overlap again" (stream 50) was already covered by window 1; "two" is stream 65;
    # "after the gap" is stream 85 -> best file time 75 (the gap isn't in the file).
    assert texts == [(10, "one"), (50, "overlap"), (65, "two"), (75, "after the gap")]
    assert t.segments[-1].words[0].start == 75 and t.duration == 90
    # A hole no window covered: transcribe normally instead.
    gappy = Stretch(project=best.project, file=best.file, offset=0, end=200, pieces=((0, 0, 200),))
    assert stitch_transcript(window_projects(session), gappy) is None


def test_a_draft_finished_after_its_window_is_still_settled(
    tmp_path: Path, settings: Settings
) -> None:
    # The window worker can review a stretch while a draft in it is still rendering
    # (seen on a slow CI runner). The draft must not stay "ready" forever.
    ws = Workspace.open_or_create(tmp_path / "session", source="https://twitch.tv/x")
    clipper = LiveClipper(ws, settings, find_tools())
    clipper._reviewed.append((0.0, 80.0, [(60.0, 90.0)]))

    def draft(cid: str, start: float, end: float) -> LiveClip:
        return LiveClip(id=cid, kind="draft", start=start, end=end, trigger="audio",
                        project="p", video="v.mp4", title="t", status="ready")  # fmt: skip

    clipper._add(draft("d001", 40.0, 75.0))  # overlaps the kept final: confirmed
    clipper._add(draft("d002", 5.0, 40.0))  # inside the window, not kept: dropped
    clipper._add(draft("d003", 70.0, 110.0))  # not inside a reviewed window yet
    saved = {c.id: c.status for c in read_model(ws.path(CLIPS_JSON), LiveClips).clips}
    assert saved == {"d001": "confirmed", "d002": "dropped", "d003": "ready"}


def test_a_facecam_set_by_the_user_is_used_from_the_first_window(
    tmp_path: Path, settings: Settings
) -> None:
    from buckclips.models import Box

    ws = Workspace.open_or_create(tmp_path / "s", source="obs")
    tools = find_tools()
    cam = LiveClipper(ws, settings, tools, facecam="0.75,0,0.25,0.3")
    assert cam._facecam == Box(x=0.75, y=0.0, w=0.25, h=0.3) and cam._facecam_known
    off = LiveClipper(ws, settings, tools, facecam="none")
    assert off._facecam is None and off._facecam_known  # never look for one
    auto = LiveClipper(ws, settings, tools)
    assert auto._facecam is None and not auto._facecam_known  # detect it in a window
    with pytest.raises(ValueError):
        LiveClipper(ws, settings, tools, facecam="1440,0,480,270")  # pixels: size unknown
