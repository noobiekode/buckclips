"""Clipping only part of a video: ingest.from_s / to_s (ADR 0039)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from buckclips.actions import clip_part, run_overrides
from buckclips.config import Settings, load_settings
from buckclips.ingest import INGEST_STAGES, IngestError
from buckclips.ingest import clip_range as cr
from buckclips.ingest.ranges import RANGES
from buckclips.layout import LAYOUT
from buckclips.media import find_tools, probe_media
from buckclips.models import (
    ChatMessage,
    MediaFiles,
    PlanIndex,
    RenderedClips,
    RenderSources,
    SourceInfo,
    SourceKind,
    TimeRange,
    Transcript,
)
from buckclips.models.candidates import Candidate, ClipKind, Selection, WhyRecord
from buckclips.models.source import Chapter, HeatmapPoint
from buckclips.pipeline import read_model, run_pipeline, write_model
from buckclips.pipeline.runner import PipelineError
from buckclips.project import open_project, project_id_for
from buckclips.render import PLAN, RENDER

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def settings_with(tmp: Path, **ingest: float) -> Settings:
    return load_settings(
        overrides={
            "paths": {"workspace_root": str(tmp / "p"), "cache_dir": str(tmp)},
            "render": {"encoder": "libx264", "quality": "draft", "short_crop": "center"},
            "ingest": ingest,
        },
        user_config=tmp / "x",
        environ={},
        load_dotenv_file=False,
    )


# --- times ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("4800", 4800), ("80:00", 4800), ("1:20:00", 4800), ("1h20m", 4800), ("90s", 90),
     ("1:02:03.5", 3723.5), (" 45 ", 45), ("2h", 7200)],
)  # fmt: skip
def test_times_are_read_in_any_common_form(text: str, seconds: float) -> None:
    assert cr.parse_time(text) == seconds


@pytest.mark.parametrize("text", ["", "soon", "1:2:3:4", "12:99x", "-5"])
def test_nonsense_is_not_a_time(text: str) -> None:
    with pytest.raises(ValueError):
        cr.parse_time(text)


def test_clock() -> None:
    assert (cr.clock(4800), cr.clock(245), cr.clock(59.6)) == ("1:20:00", "4:05", "1:00")


def test_the_part_is_checked_before_anything_runs() -> None:
    assert clip_part(None, None) is None
    assert clip_part("", " ") is None
    assert clip_part("1:20:00", "2:05:00") == (4800, 7500)
    assert clip_part("10:00", None) == (600, None)
    assert clip_part(None, "5:00") == (0.0, 300)
    with pytest.raises(ValueError, match="at least 30 seconds"):
        clip_part("2:05:00", "1:20:00")
    with pytest.raises(ValueError, match="from"):
        clip_part("later", None)
    assert run_overrides(from_time="1:20:00", to_time="2:05:00")["ingest"] == {
        "from_s": 4800.0, "to_s": 7500.0,
    }  # fmt: skip
    assert run_overrides(from_time="10:00")["ingest"] == {"from_s": 600.0, "to_s": 0.0}


# --- the part, as the project sees it ------------------------------------------------


def _source(duration: float = 3600) -> SourceInfo:
    return SourceInfo.new(
        kind=SourceKind.URL, input="https://x.y/v", platform="youtube", title="Long stream",
        duration=duration, download_mode="staged",
        chapters=[Chapter(start=0, end=1000, title="Intro"),
                  Chapter(start=1000, end=2500, title="Boss"),
                  Chapter(start=2500, end=3600, title="Outro")],
        heatmap=[HeatmapPoint(start=t, end=t + 100, value=0.5) for t in range(0, 3600, 100)],
    )  # fmt: skip


def test_resolve_checks_the_part_against_the_video(tmp_path: Path) -> None:
    assert cr.resolve(settings_with(tmp_path), 3600) is None
    s = settings_with(tmp_path, from_s=1200, to_s=9999)
    assert cr.resolve(s, 3600) == TimeRange(start=1200, end=3600)  # the end is clamped
    assert cr.resolve(settings_with(tmp_path, from_s=0, to_s=3600), 3600) is None  # all of it
    with pytest.raises(IngestError, match="only 1:00:00 long"):
        cr.resolve(settings_with(tmp_path, from_s=4000), 3600)
    with pytest.raises(IngestError, match="too short"):
        cr.resolve(settings_with(tmp_path, from_s=3590), 3600)


def test_metadata_moves_into_project_time() -> None:
    info = cr.apply(_source(), TimeRange(start=1200, end=2700))
    assert info.duration == 1500 and info.full_duration == 3600
    assert info.clip_range == TimeRange(start=1200, end=2700)
    assert [(c.title, c.start, c.end) for c in info.chapters] == [
        ("Boss", 0, 1300), ("Outro", 1300, 1500),
    ]  # fmt: skip
    assert info.heatmap[0].start == 0 and info.heatmap[-1].end == 1500
    assert cr.offset(info) == 1200 and cr.offset(_source()) == 0
    assert cr.apply(_source(), None) == _source()


def test_chat_outside_the_part_is_dropped_and_the_rest_moved() -> None:
    msgs = [ChatMessage(t=t, author="a", text="hi") for t in (10, 1200, 1500.5, 2700)]
    kept = cr.shift_chat(msgs, TimeRange(start=1200, end=2700))
    assert [m.t for m in kept] == [0, 300.5]


def test_each_part_is_its_own_project(tmp_path: Path) -> None:
    url = "https://www.youtube.com/watch?v=abc"
    whole = project_id_for(url)
    first = project_id_for(url, (4800, 7500))
    assert first != whole and first.startswith("youtube-abc-1-20-00-2-05-00-")
    assert project_id_for(url, (4800, None)) not in (whole, first)
    ws = open_project(url, settings_with(tmp_path, from_s=4800, to_s=7500))
    assert ws.root.name == first


# --- end to end on a real file ----------------------------------------------------------

RED, GREEN, BLUE = "0xd02020", "0x20c040", "0x2040e0"


def _three_colours(path: Path) -> Path:
    """60 s: red 0-20 s, green 20-40 s, blue 40-60 s, with a tone throughout."""
    tools = find_tools()
    inputs: list[str] = []
    for c in (RED, GREEN, BLUE):
        inputs += ["-f", "lavfi", "-i", f"color=c={c}:s=640x360:r=25:d=20"]
    subprocess.run(
        [str(tools.ffmpeg), "-v", "error", "-y", *inputs,
         "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=60",
         "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
         "-map", "[v]", "-map", "3:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", str(path)],
        check=True,
    )  # fmt: skip
    return path


def _mean_rgb(video: Path, at: float, *, width: int, height: int) -> np.ndarray:
    raw = subprocess.run(
        [str(find_tools().ffmpeg), "-v", "error", "-ss", f"{at}", "-i", str(video),
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    frame = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 3)
    return frame.reshape(-1, 3).mean(axis=0)


@needs_ffmpeg
def test_only_the_part_is_analysed_and_clips_come_from_it(tmp_path: Path) -> None:
    video = _three_colours(tmp_path / "three.mp4")
    settings = settings_with(tmp_path, from_s=20, to_s=50)  # green, then 10 s of blue
    ws = open_project(str(video), settings)
    run_pipeline(ws, settings, INGEST_STAGES)

    source = read_model(ws.path("source.json"), SourceInfo)
    assert source.duration == 30 and source.full_duration == pytest.approx(60, abs=0.2)
    assert source.clip_range == TimeRange(start=20, end=50)
    media = read_model(ws.path("media.json"), MediaFiles)
    tools = find_tools()
    assert probe_media(tools, ws.path(media.audio)).duration == pytest.approx(30, abs=0.1)
    assert media.proxy is not None and media.render_offset == 20
    proxy = ws.path(media.proxy)
    assert probe_media(tools, proxy).duration == pytest.approx(30, abs=0.2)
    # Project time 0 is source time 20 s: the proxy starts green.
    pw, ph = probe_media(tools, proxy).video.width, probe_media(tools, proxy).video.height  # type: ignore[union-attr]
    r, g, b = _mean_rgb(proxy, 1.0, width=pw, height=ph)
    assert g > r and g > b

    # A clip at project time 12-24 s is source 32-44 s: green, then blue from 20 s (40 s).
    write_model(ws.path("transcript.json"), Transcript.new(backend="none", model="none",
                                                           duration=30))  # fmt: skip
    why = WhyRecord(peak_time=16, fused_at_peak=1, agreeing_signals=[])
    write_model(ws.path("selection.json"), Selection.new(short=[Candidate(
        id="s01", kind=ClipKind.SHORT, start=12, end=24, peak=16, signal_score=1, score=1,
        why=why)]))  # fmt: skip
    run_pipeline(ws, settings, [LAYOUT, PLAN, RANGES, RENDER])
    rng = read_model(ws.path("ranges.json"), RenderSources).clips["s01"]
    assert rng.offset == -20 and rng.start == 0 and rng.end == 30
    clip = read_model(ws.path("clips/index.json"), RenderedClips).clips[0]
    out = ws.path(clip.path)
    ow, oh = 360, 640
    r1, g1, b1 = _mean_rgb(out, 2.0, width=ow, height=oh)  # source 34 s: green
    r2, g2, b2 = _mean_rgb(out, 10.0, width=ow, height=oh)  # source 42 s: blue
    assert g1 > r1 and g1 > b1, (r1, g1, b1)
    assert b2 > r2 and b2 > g2, (r2, g2, b2)
    assert read_model(ws.path("plans/index.json"), PlanIndex).plans


@needs_ffmpeg
def test_a_part_past_the_end_fails_before_anything_is_made(tmp_path: Path) -> None:
    video = _three_colours(tmp_path / "three.mp4")
    settings = settings_with(tmp_path, from_s=120)
    ws = open_project(str(video), settings)
    with pytest.raises(PipelineError, match="only 1:00 long"):
        run_pipeline(ws, settings, INGEST_STAGES)
    assert not ws.path("media").exists() or not any(ws.path("media").iterdir())


@needs_ffmpeg
def test_a_part_of_a_long_video_downloads_whole_low_res_then_cuts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ranged downloads run at ~2x real time; whole low-res ones at full speed."""
    from buckclips.ingest import stages, ytdlp
    from buckclips.pipeline import Workspace

    video = _three_colours(tmp_path / "three.mp4")
    asked: list[object] = []

    def fake_download(url: str, settings: object, **kw: object) -> list[Path]:
        asked.append(kw.get("ranges"))
        out = Path(str(kw["out_template"]).replace("%(ext)s", "mp4"))
        shutil.copyfile(video, out)
        return [out]

    monkeypatch.setattr(ytdlp, "download", fake_download)
    settings = settings_with(tmp_path, from_s=20, to_s=50)
    ws = Workspace.open_or_create(tmp_path / "staged", source="https://x.y/v")
    source = cr.apply(_source(60).model_copy(update={"duration": 60, "chapters": [],
                                                     "heatmap": []}),
                      TimeRange(start=20, end=50))  # fmt: skip
    write_model(ws.path("source.json"), source)
    run_pipeline(ws, settings, [stages.ANALYSIS])

    assert asked == [None, None]  # whole files, never ranged
    media = read_model(ws.path("media.json"), MediaFiles)
    tools = find_tools()
    assert probe_media(tools, ws.path(media.audio)).duration == pytest.approx(30, abs=0.1)
    assert media.proxy is not None
    proxy = ws.path(media.proxy)
    assert probe_media(tools, proxy).duration == pytest.approx(30, abs=0.2)
    pv = probe_media(tools, proxy).video
    assert pv is not None
    r, g, b = _mean_rgb(proxy, 1.0, width=pv.width, height=pv.height)
    assert g > r and g > b  # project time 0 is source time 20 s: green
    assert not list(ws.path("media").glob("*_src.*"))  # the downloads were cleaned up


@needs_ffmpeg
def test_a_small_part_of_a_long_video_is_downloaded_on_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """3 minutes of a 6-hour stream: the whole low-res video took 14 minutes."""
    from buckclips.ingest import stages, ytdlp
    from buckclips.pipeline import Workspace

    video = _three_colours(tmp_path / "three.mp4")
    asked: list[object] = []

    def fake_download(url: str, settings: object, **kw: object) -> list[Path]:
        asked.append(kw.get("ranges"))
        out = Path(str(kw["out_template"]).replace("%(ext)s", "mp4"))
        shutil.copyfile(video, out)  # stands in for the part yt-dlp cut
        return [out]

    monkeypatch.setattr(ytdlp, "download", fake_download)
    settings = settings_with(tmp_path, from_s=600, to_s=660)
    ws = Workspace.open_or_create(tmp_path / "staged", source="https://x.y/v")
    source = cr.apply(_source(6 * 3600).model_copy(update={"chapters": [], "heatmap": []}),
                      TimeRange(start=600, end=660))  # fmt: skip
    write_model(ws.path("source.json"), source)
    run_pipeline(ws, settings, [stages.ANALYSIS])

    assert asked == [[(600, 660)], [(600, 660)]]  # audio and proxy, the part only
    media = read_model(ws.path("media.json"), MediaFiles)
    assert media.proxy == "media/proxy.mp4"  # already the part: used as is, not cut again
    tools = find_tools()
    assert probe_media(tools, ws.path(media.audio)).duration == pytest.approx(60, abs=0.1)
