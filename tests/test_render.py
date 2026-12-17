from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from buckclips.config import CaptionSettings, Settings, load_settings
from buckclips.detect import DETECT_CANDIDATES, DETECT_RANK
from buckclips.ingest import INGEST_STAGES
from buckclips.ingest.ranges import RANGES, find_offset
from buckclips.media import find_tools, probe_media, run_ffmpeg
from buckclips.models import (
    AudioPlan,
    CaptionPlan,
    ClipFormat,
    CropKey,
    EditPlan,
    Layout,
    PlanIndex,
    RangeFile,
    RenderedClips,
    RenderSources,
    Segment,
    TimeRange,
    Transcript,
    Word,
)
from buckclips.pipeline import read_model, run_pipeline, write_model
from buckclips.project import open_project
from buckclips.render import PLAN, RENDER, motion_track, render_plan
from buckclips.render.captions import (
    SAFE_ZONES,
    STYLES,
    TimedWord,
    ass_colour,
    build_ass,
    output_words,
    paginate,
)
from buckclips.render.graph import (
    SourceFacts,
    output_spec,
    parse_loudnorm,
    sendcmd_script,
    x_at,
)
from buckclips.render.reframe import (
    TRACK_WIDTH,
    camera_path,
    crop_fraction,
    motion_targets,
    simplify,
)
from buckclips.signals import SIGNALS
from buckclips.testing.synth import SynthSpec, make_chat, make_stream

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    for key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    return load_settings(
        overrides={
            "paths": {"workspace_root": str(tmp_path / "projects"), "cache_dir": str(tmp_path)},
            "render": {"encoder": "libx264", "quality": "draft"},
        },
        user_config=tmp_path / "x",
        environ={},
        load_dotenv_file=False,
    )


def _src(w: int = 1920, h: int = 1080, fps: float = 60.0) -> SourceFacts:
    return SourceFacts(path=Path("x.mp4"), offset=0.0, width=w, height=h, fps=fps,
                       video_index=0, audio_index=1)  # fmt: skip


# --- output geometry -------------------------------------------------------------


def test_output_spec_short_side_and_fps_cap() -> None:
    assert output_spec(ClipFormat.SHORT_9X16, _src(), 1080, 60) == output_spec(
        ClipFormat.SHORT_9X16, _src(fps=144), 1080, 60
    )
    short = output_spec(ClipFormat.SHORT_9X16, _src(), 1080, 60)
    assert (short.width, short.height, short.fps) == (1080, 1920, 60)
    long = output_spec(ClipFormat.LONG_16X9, _src(), 1080, 60)
    assert (long.width, long.height) == (1920, 1080)
    small = output_spec(ClipFormat.SHORT_9X16, _src(1280, 720, 30), 1080, 60)
    assert (small.width, small.height, small.fps) == (720, 1280, 30)  # never inflated


def test_crop_fraction() -> None:
    assert crop_fraction(1920, 1080, (9, 16)) == pytest.approx(0.3164, abs=1e-3)
    assert crop_fraction(1080, 1920, (9, 16)) == pytest.approx(1.0)


# --- crop track → sendcmd ---------------------------------------------------------


def test_x_at_holds_and_interpolates() -> None:
    track = [CropKey(t=10, x=0.3), CropKey(t=12, x=0.7)]
    assert x_at(track, 5) == 0.3
    assert x_at(track, 11) == pytest.approx(0.5)
    assert x_at(track, 20) == 0.7


def test_sendcmd_static_track_needs_no_script() -> None:
    left, script = sendcmd_script([CropKey(t=0, x=0.5)], TimeRange(start=5, end=20),
                                  "crop@c0", 1920, 608)  # fmt: skip
    assert script is None
    assert left == pytest.approx(960 - 304)


def test_sendcmd_ramps_are_segment_relative_and_comma_free() -> None:
    track = [CropKey(t=10, x=0.3), CropKey(t=12, x=0.7), CropKey(t=30, x=0.7)]
    left, script = sendcmd_script(track, TimeRange(start=8, end=20), "crop@c1", 1920, 608)
    assert script is not None
    lines = script.strip().splitlines()
    assert lines[0].startswith("0.000 crop@c1 x ")  # hold from segment start
    assert lines[1].startswith("2.000 crop@c1 x ")  # ramp starts at source t=10
    assert "(t-2.000)/2.000" in lines[1]
    assert all("," not in line and line.endswith(";") for line in lines)
    assert left == pytest.approx(0.3 * 1920 - 304)


# --- reframing math ----------------------------------------------------------------


def test_motion_targets_follow_the_moving_columns() -> None:
    cols = np.full((4, TRACK_WIDTH), 0.1)
    cols[1, 118:122] = 40.0  # action near 75 % of the width
    cols[2, :] = 3.0  # even change everywhere (camera pan): stay centred
    targets = motion_targets(cols)
    assert np.isnan(targets[0])  # still frame
    assert targets[1] == pytest.approx(0.75, abs=0.02)
    assert targets[2] == pytest.approx(0.5)


def test_camera_holds_in_dead_zone_then_pans_at_capped_speed() -> None:
    fps = 4.0
    targets = np.concatenate([np.full(20, 0.55), np.full(40, 0.8)])
    path = camera_path(targets, fps, half_width=0.16, dead_zone=0.1, max_speed=0.2)
    assert np.allclose(path[:20], path[0])  # 0.55 is inside the dead zone of 0.55
    steps = np.abs(np.diff(path))
    assert steps.max() <= 0.2 / fps + 1e-9
    assert path[-1] == pytest.approx(0.8, abs=0.03)


def test_camera_ignores_a_brief_flurry() -> None:
    fps = 4.0
    targets = np.full(40, 0.5)
    targets[8:11] = 0.8  # 0.75 s of action off to the side, then back
    path = camera_path(targets, fps, half_width=0.16, dead_zone=0.1, max_speed=0.25)
    assert np.allclose(path, 0.5)


def test_simplify_keeps_only_corners() -> None:
    t = np.arange(10.0)
    v = np.concatenate([np.linspace(0, 1, 5), np.full(5, 1.0)])
    keep = simplify(t, v)
    assert keep[0] == 0 and keep[-1] == 9 and len(keep) <= 4


# --- alignment, loudness, model ------------------------------------------------------


def test_find_offset_is_sample_exact() -> None:
    rng = np.random.default_rng(3)
    audio = rng.normal(0, 0.1, 16000 * 60)
    snippet = audio[16000 * 31 + 123 : 16000 * 31 + 123 + 16000 * 8]
    lo = 16000 * 10
    position, confidence = find_offset(audio[lo : 16000 * 55], snippet, lo)
    assert position == pytest.approx(31 + 123 / 16000, abs=1e-6)
    assert confidence > 0.99
    _, unrelated = find_offset(audio[lo:], rng.normal(0, 0.1, 16000 * 8), lo)
    assert unrelated < 0.2


def test_parse_loudnorm() -> None:
    fields = {"input_i": "-23.5", "input_tp": "-4.0", "input_lra": "3.1",
              "input_thresh": "-33.9", "target_offset": "0.2"}  # fmt: skip
    log = "noise\n[Parsed_loudnorm_0 @ 0x1]\n" + json.dumps(fields, indent=1) + "\n"
    assert parse_loudnorm(log) == fields
    assert parse_loudnorm(log.replace("-23.5", "-inf")) is None
    assert parse_loudnorm("no json here") is None


def test_edit_plan_validation() -> None:
    audio = AudioPlan(target_lufs=-14, true_peak_db=-1, lra=11)
    seg = [TimeRange(start=1, end=5)]
    with pytest.raises(ValidationError):
        Layout(kind="crop")
    with pytest.raises(ValidationError):
        EditPlan.new(id="../evil", format=ClipFormat.LONG_16X9, segments=seg,
                     layout=Layout(kind="fit"), audio=audio)  # fmt: skip
    plan = EditPlan.new(id="s01", format=ClipFormat.LONG_16X9,
                        segments=[*seg, TimeRange(start=10, end=12)],
                        layout=Layout(kind="fit"), audio=audio)  # fmt: skip
    assert plan.duration == 6 and plan.span == TimeRange(start=1, end=12)


# --- with ffmpeg -------------------------------------------------------------------


def _moving_box(path: Path) -> Path:
    # A white square crossing a grey frame left to right over 12 s.
    run_ffmpeg(find_tools(), [
        "-f", "lavfi", "-i",
        "color=c=gray:s=640x360:r=30:d=12[bg];color=c=white:s=60x60:r=30:d=12[box];"
        "[bg][box]overlay=x='20+t*45':y=150",
        "-f", "lavfi", "-i", "sine=f=440:d=12",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-shortest", str(path),
    ])  # fmt: skip
    return path


@needs_ffmpeg
def test_motion_track_follows_a_moving_object(tmp_path: Path) -> None:
    video = _moving_box(tmp_path / "box.mp4")
    half = crop_fraction(640, 360, (9, 16)) / 2
    keys = motion_track(find_tools(), video, 0.0, 12.0, 640, 360,
                        half_width=half, dead_zone=0.1, max_speed=0.25)  # fmt: skip
    assert len(keys) >= 2
    assert keys[-1].x > keys[0].x + 0.3
    assert all(half - 1e-4 <= k.x <= 1 - half + 1e-4 for k in keys)


def _bright_columns(tools_video: Path, at: float) -> np.ndarray:
    tools = find_tools()
    raw = subprocess.run(
        [str(tools.ffmpeg), "-v", "error", "-ss", str(at), "-i", str(tools_video),
         "-frames:v", "1", "-vf", "format=gray", "-f", "rawvideo", "pipe:1"],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    info = probe_media(tools, tools_video)
    assert info.video is not None
    frame = np.frombuffer(raw, dtype=np.uint8).reshape(info.video.height, info.video.width)
    result: np.ndarray = np.flatnonzero((frame > 240).sum(axis=0))
    return result


@needs_ffmpeg
def test_render_keeps_a_moving_object_in_a_9x16_crop(tmp_path: Path, settings: Settings) -> None:
    video = _moving_box(tmp_path / "box.mp4")
    ws = open_project(str(video), settings)
    half = crop_fraction(640, 360, (9, 16)) / 2
    keys = motion_track(find_tools(), video, 0.0, 12.0, 640, 360,
                        half_width=half, dead_zone=0.1, max_speed=0.25)  # fmt: skip
    plan = EditPlan.new(
        id="box",
        format=ClipFormat.SHORT_9X16,
        segments=[TimeRange(start=1.0, end=11.0)],
        layout=Layout(kind="crop", crop_track=keys, tracking="motion"),
        audio=AudioPlan(target_lufs=-14, true_peak_db=-1, lra=11),
    )
    clip = render_plan(ws, settings, plan, RangeFile(path=str(video), offset=0, start=0, end=12))
    out = ws.path(clip.path)
    info = probe_media(find_tools(), out)
    assert info.video is not None and (info.video.width, info.video.height) == (360, 640)
    assert info.duration == pytest.approx(10.0, abs=0.15)
    assert ws.path("clips/box/crop0.cmd").exists()
    # The box (x = 20+45t) leaves a centred crop early on; tracking must keep it in view.
    for t in (1.0, 5.0, 8.5):
        assert _bright_columns(out, t).size > 0, f"object out of frame at {t}s"


def _fake_transcript(ws_path: Path, duration: float) -> None:
    words = [Word(start=40.2, end=40.6, text=" what"), Word(start=40.7, end=41.2, text=" was")]
    write_model(
        ws_path,
        Transcript.new(backend="none", model="none", duration=duration, language="en",
                       segments=[Segment(start=40.2, end=41.2, text="what was", words=words)]),
    )  # fmt: skip


def _loudness(path: Path) -> float:
    tools = find_tools()
    proc = subprocess.run(
        [str(tools.ffmpeg), "-hide_banner", "-nostats", "-i", str(path), "-vn",
         "-af", "loudnorm=print_format=json", "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    measured = parse_loudnorm(proc.stderr)
    assert measured is not None
    return float(measured["input_i"])


@needs_ffmpeg
def test_pipeline_renders_selected_clips(tmp_path: Path, settings: Settings) -> None:
    spec = SynthSpec(duration=150, bursts=((40.0, 44.0), (110.0, 113.0)), width=640, height=360)
    video = make_stream(find_tools(), tmp_path / "s.mp4", spec)
    chat = make_chat(tmp_path / "chat.jsonl", spec)
    ws = open_project(str(video), settings, chat_file=chat)
    run_pipeline(ws, settings, INGEST_STAGES)
    _fake_transcript(ws.path("transcript.json"), spec.duration)
    run_pipeline(ws, settings, [SIGNALS, DETECT_CANDIDATES, DETECT_RANK, PLAN, RANGES, RENDER])

    index = read_model(ws.path("plans/index.json"), PlanIndex)
    assert index.plans
    clips = read_model(ws.path("clips/index.json"), RenderedClips)
    assert [c.id for c in clips.clips] == [p.id for p in index.plans]
    shorts = [c for c in clips.clips if c.format is ClipFormat.SHORT_9X16]
    assert shorts
    for c in clips.clips:
        info = probe_media(find_tools(), ws.path(c.path))
        assert info.video is not None and info.audio
        assert (info.video.width, info.video.height) == (c.width, c.height)
        assert info.duration == pytest.approx(c.duration, abs=0.15)
    assert _loudness(ws.path(shorts[0].path)) == pytest.approx(-14, abs=1.5)
    plan = read_model(ws.path(index.plans[0].path), EditPlan)
    assert plan.provenance is not None and plan.provenance.why_ref.startswith("selection.json#")

    # Editing one plan by hand re-renders only that clip.
    first, *rest = clips.clips
    edited = read_model(ws.path(index.plans[0].path), EditPlan)
    seg = edited.segments[0]
    edited.segments = [TimeRange(start=seg.start + 1, end=seg.end)]
    write_model(ws.path(index.plans[0].path), edited)
    before = {c.id: ws.path(c.path).stat().st_mtime_ns for c in rest}
    run_pipeline(ws, settings, [RANGES, RENDER])
    after = read_model(ws.path("clips/index.json"), RenderedClips)
    assert after.clips[0].duration == pytest.approx(first.duration - 1, abs=0.01)
    assert {c.id: ws.path(c.path).stat().st_mtime_ns for c in rest} == before


@needs_ffmpeg
def test_staged_ranges_are_aligned_by_audio(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = SynthSpec(duration=90, bursts=((40.0, 44.0),), width=320, height=180, facecam=False)
    video = make_stream(find_tools(), tmp_path / "s.mp4", spec)
    ws = open_project(str(video), settings)
    run_pipeline(ws, settings, INGEST_STAGES)
    # Pretend this is a staged URL project: no full-quality file yet.
    media = json.loads(ws.path("media.json").read_text())
    media["render_source"] = None
    ws.path("media.json").write_text(json.dumps(media))
    snap = 1.37  # a keyframe this far before the requested start

    calls: list[list[tuple[float, float]]] = []

    def fake_download(url: str, s: Settings, *, out_template: Path, ranges: list[tuple[float,
                      float]], **kw: object) -> list[Path]:  # fmt: skip
        # Like yt-dlp with several sections: one call, one file per section, named by
        # the section's start (%(section_start)s), each cut on an earlier keyframe.
        calls.append(list(ranges))
        out = []
        for a, b in ranges:
            path = Path(str(out_template).replace("%(section_start)s", str(a))
                        .replace("%(ext)s", "mp4"))  # fmt: skip
            run_ffmpeg(find_tools(), ["-ss", str(a - snap), "-t", str(b - a + snap), "-i",
                                      str(video), "-c:v", "libx264", "-preset", "ultrafast",
                                      "-c:a", "aac", str(path)])  # fmt: skip
            out.append(path)
        return out

    monkeypatch.setattr("buckclips.ingest.ranges.ytdlp.download", fake_download)
    plans = {"s01": (35.0, 50.0), "s02": (15.0, 25.0)}
    for clip_id, (start, end) in plans.items():
        audio = AudioPlan(target_lufs=-14, true_peak_db=-1, lra=11)
        write_model(ws.path(f"plans/{clip_id}.json"), EditPlan.new(
            id=clip_id, format=ClipFormat.LONG_16X9, segments=[TimeRange(start=start, end=end)],
            layout=Layout(kind="fit"), audio=audio))  # fmt: skip
    write_model(ws.path("plans/index.json"), PlanIndex.new(plans=[
        {"id": c, "path": f"plans/{c}.json", "format": "long_16x9", "score": 1.0}
        for c in plans]))  # fmt: skip
    run_pipeline(ws, settings, [RANGES])
    assert len(calls) == 1 and len(calls[0]) == 2  # every range in one yt-dlp call
    pad = settings.ingest.range_padding_s
    clips = read_model(ws.path("ranges.json"), RenderSources).clips
    for clip_id, (start, end) in plans.items():
        rng = clips[clip_id]
        assert rng.path == f"media/ranges/{clip_id}.mp4" and ws.path(rng.path).exists()
        assert rng.aligned
        assert rng.offset == pytest.approx(start - pad - snap, abs=0.03)
        assert rng.covers(TimeRange(start=start, end=end))


# --- captions ------------------------------------------------------------------------


def _words(texts: list[str], start: float = 10.0, step: float = 0.5) -> list[Word]:
    return [Word(start=start + i * step, end=start + i * step + 0.4, text=f" {t}")
            for i, t in enumerate(texts)]  # fmt: skip


def _caption_plan(words: list[Word], segments: list[TimeRange], style: str = "default",
                  fmt: ClipFormat = ClipFormat.SHORT_9X16) -> EditPlan:  # fmt: skip
    return EditPlan.new(id="c", format=fmt, segments=segments,
                        layout=Layout(kind="crop", crop_track=[CropKey(t=0, x=0.5)]),
                        captions=CaptionPlan(style=style, words=words),
                        audio=AudioPlan(target_lufs=-14, true_peak_db=-1, lra=11))  # fmt: skip


def _captions(**overrides: object) -> CaptionSettings:
    defaults = load_settings(user_config=Path("/nonexistent"), environ={}, load_dotenv_file=False)
    return defaults.captions.model_copy(update={"style": "bold", **overrides})


def test_output_words_follow_segments_in_play_order() -> None:
    words = _words(["a", "b", "c", "d"], start=10.0, step=1.0)  # 10, 11, 12, 13
    timed = output_words(words, [TimeRange(start=12, end=14), TimeRange(start=10, end=11)])
    assert [w.text for w in timed] == ["c", "d", "a"]
    assert timed[0].start == pytest.approx(0.0) and timed[2].start == pytest.approx(2.0)


def test_paginate_breaks_on_size_pause_and_sentence() -> None:
    ws = [TimedWord(0.0, 0.3, "one"), TimedWord(0.4, 0.7, "two."), TimedWord(0.8, 1.0, "three"),
          TimedWord(2.5, 2.8, "four"), TimedWord(2.9, 3.1, "five"), TimedWord(3.2, 3.4, "six"),
          TimedWord(3.5, 3.7, "seven")]  # fmt: skip
    pages = [[w.text for w in p] for p in paginate(ws, max_words=3, max_chars=40, pause_s=0.6)]
    assert pages == [["one", "two."], ["three"], ["four", "five", "six"], ["seven"]]
    assert all(len(" ".join(p)) <= 9 for p in
               ([w.text for w in p] for p in paginate(ws, 9, 9, 9)))  # fmt: skip


def test_ass_highlights_each_word_without_gaps() -> None:
    cs = _captions(short_max_chars=30, long_max_chars=40, safe_zone="none")
    plan = _caption_plan(
        _words(["what", "was", "that", "{\\b1}hack"]), [TimeRange(start=9, end=13)]
    )
    ass = build_ass(plan, 1080, 1920, cs)
    assert ass is not None
    events = [line for line in ass.splitlines() if line.startswith("Dialogue:")]
    assert len(events) == 4  # one per word
    assert "PlayResX: 1080" in ass and "Poppins ExtraBold" in ass
    assert all("\\pos(540,1344)" in e for e in events)
    assert "{\\c&H0000D4FF}WHAT{\\r} WAS THAT" in events[0]
    assert "(/B1)HACK" in ass  # transcript text cannot inject ASS override tags
    # Each word's event ends exactly where the next begins: the highlight never blinks.
    ends = [e.split(",")[2] for e in events[:2]]
    starts = [e.split(",")[1] for e in events[1:3]]
    assert ends == starts
    clean = build_ass(_caption_plan(plan.captions.words if plan.captions else [],  # one per page
                                    plan.segments, style="clean"), 1080, 1920, cs)  # fmt: skip
    assert clean is not None
    assert sum(line.startswith("Dialogue:") for line in clean.splitlines()) == 2
    assert {"bold", "pop", "boxed", "clean"} <= set(STYLES)  # old plans keep working


def test_every_caption_style_is_offered_everywhere() -> None:
    # Config, the web app's gallery and its preview pictures all list the same styles.
    from typing import get_args

    from buckclips.config import CaptionStyleName

    assert set(get_args(CaptionStyleName)) == set(STYLES)
    root = Path(__file__).resolve().parent.parent
    api_ts = (root / "web" / "lib" / "api.ts").read_text(encoding="utf-8")
    block = api_ts[api_ts.index("export const CAPTION_STYLES") :].split("];", 1)[0]
    assert set(re.findall(r'id: "([a-z]+)"', block)) == set(STYLES)
    for name in STYLES:
        assert (root / "web" / "public" / "captions" / f"{name}.webp").is_file(), name


@pytest.mark.parametrize("name", sorted(STYLES))
def test_every_caption_style_builds(name: str) -> None:
    cs = _captions(style=name)
    plan = _caption_plan(_words(["no", "way", "bro"]), [TimeRange(start=9, end=12)])
    ass = build_ass(plan, 1080, 1920, cs)
    assert ass is not None and f"Style: Main,{STYLES[name].font}," in ass
    assert any(line.startswith("Dialogue: 0,") for line in ass.splitlines())


def test_word_box_sits_on_a_layer_above_the_page() -> None:
    cs = _captions(style="punch", safe_zone="none")
    plan = _caption_plan(_words(["no", "way", "bro"]), [TimeRange(start=9, end=12)])
    ass = build_ass(plan, 1080, 1920, cs)
    assert ass is not None and "Style: WordBox," in ass
    page = [line for line in ass.splitlines() if line.startswith("Dialogue: 0,")]
    boxes = [line for line in ass.splitlines() if line.startswith("Dialogue: 2,")]
    assert len(page) == len(boxes) == 3  # one box per active word, same timing
    for p, b in zip(page, boxes, strict=True):
        assert p.split(",")[1:3] == b.split(",")[1:3]
        assert "\\pos(540,1344)" in b
    # Only the active word is visible on the box layer; the rest keep the layout.
    assert "{\\1a&HFF&\\3a&HFF&\\4a&HFF&}NO \\h{\\1a&H00&\\3a&H00&" in boxes[1]
    assert "NO \\h" in page[1]  # both layers use the same gap


def test_neon_glows_and_recolours_the_active_outline() -> None:
    cs = _captions(style="neon")
    plan = _caption_plan(_words(["no", "way"]), [TimeRange(start=9, end=12)])
    ass = build_ass(plan, 1080, 1920, cs)
    assert ass is not None and "\\blur" in ass and "\\3c&H00FF00D6" in ass


def _pos(line: str) -> tuple[int, int]:
    m = re.search(r"\\pos\((\d+),(\d+)\)", line)
    assert m is not None, line
    return int(m.group(1)), int(m.group(2))


def _style_margins(ass: str, name: str) -> tuple[int, int]:
    """MarginL and MarginR of an ASS style line."""
    fields = next(ln for ln in ass.splitlines() if ln.startswith(f"Style: {name},")).split(",")
    return int(fields[19]), int(fields[20])


def test_all_safe_zone_covers_every_platform() -> None:
    every = SAFE_ZONES["all"]
    for name, zone in SAFE_ZONES.items():
        for edge in ("top", "bottom", "left", "right"):
            assert 0 <= getattr(zone, edge) <= getattr(every, edge) < 0.5, (name, edge)
    from typing import get_args

    field = CaptionSettings.model_fields["safe_zone"].annotation
    assert set(get_args(field)) == set(SAFE_ZONES)


@pytest.mark.parametrize("zone_name", ["all", "tiktok", "shorts", "reels"])
@pytest.mark.parametrize("wanted", [0.12, 0.70, 0.95])
def test_short_captions_stay_inside_the_safe_zone(zone_name: str, wanted: float) -> None:
    w, h = 1080, 1920
    zone = SAFE_ZONES[zone_name]
    cs = _captions(safe_zone=zone_name, short_position=wanted)
    ass = build_ass(
        _caption_plan(_words(["no", "way", "bro"]), [TimeRange(start=9, end=12)]), w, h, cs
    )
    assert ass is not None
    x, y = _pos(next(ln for ln in ass.splitlines() if ln.startswith("Dialogue: 0,")))
    size = round(STYLES["bold"].size * h)
    # The whole block (up to two lines) fits between the covered top and bottom.
    assert zone.top * h <= y - size * 1.2 and y + size * 1.2 <= (1 - zone.bottom) * h
    # Wrapping stops short of the buttons on the right; the text is centred between.
    left, right = _style_margins(ass, "Main")
    assert left >= zone.left * w - 1 and right >= zone.right * w - 1
    assert x == (left + w - right) // 2


def test_position_inside_the_zone_is_kept() -> None:
    cs = _captions(safe_zone="tiktok", short_position=0.6)
    ass = build_ass(_caption_plan(_words(["gg"]), [TimeRange(start=9, end=12)]), 1080, 1920, cs)
    assert ass is not None and _pos(ass.splitlines()[-1])[1] == round(1920 * 0.6)


def test_no_safe_zone_keeps_the_old_placement() -> None:
    cs = _captions(safe_zone="none")
    ass = build_ass(_caption_plan(_words(["gg"]), [TimeRange(start=9, end=12)]), 1080, 1920, cs)
    assert ass is not None and "\\pos(540,1344)" in ass


def test_hook_stays_below_the_apps_header() -> None:
    cs = _captions(safe_zone="all")
    plan = _caption_plan(_words(["gg"]), [TimeRange(start=9, end=12)]).model_copy(
        update={"hook": "Watch this"}
    )
    ass = build_ass(plan, 1080, 1920, cs)
    assert ass is not None
    hook = next(ln for ln in ass.splitlines() if ",Hook," in ln)
    x, y = _pos(hook)
    assert y >= SAFE_ZONES["all"].top * 1920
    left, right = _style_margins(ass, "Hook")
    assert right >= SAFE_ZONES["all"].right * 1080 - 1 and x == (left + 1080 - right) // 2


def test_long_clips_ignore_the_safe_zone() -> None:
    cs = _captions(safe_zone="all")
    plan = _caption_plan(_words(["gg"]), [TimeRange(start=9, end=12)], fmt=ClipFormat.LONG_16X9)
    ass = build_ass(plan, 1920, 1080, cs)
    assert ass is not None and _style_margins(ass, "Main") == (115, 115)
    assert "\\pos(" not in ass.split("[Events]")[1]


def test_no_words_means_no_caption_file() -> None:
    cs = _captions()
    plan = _caption_plan(_words(["late"], start=50.0), [TimeRange(start=1, end=5)])
    assert build_ass(plan, 1080, 1920, cs) is None


@needs_ffmpeg
def test_captions_are_burned_in(tmp_path: Path, settings: Settings) -> None:
    if not find_tools().has_libass:
        pytest.skip("ffmpeg without libass")
    video = _moving_box(tmp_path / "box.mp4")
    # The test video's white box crosses the default (safe-zone) caption height and
    # would read as text; placement has its own tests, this one checks burning in.
    captions = settings.captions.model_copy(update={"safe_zone": "none"})
    settings = settings.model_copy(update={"captions": captions})
    ws = open_project(str(video), settings)
    words = _words(["what", "was", "that"], start=2.0)
    plan = _caption_plan(words, [TimeRange(start=1.0, end=5.0)])
    clip = render_plan(ws, settings, plan, RangeFile(path=str(video), offset=0, start=0, end=12))
    assert clip.captions_burned and ws.path("clips/c/captions.ass").exists()
    out = ws.path(clip.path)
    tools = find_tools()
    # Where the captions are, from the ASS itself (output pixels): the safe zone moves
    # them, so the band can't be a fixed fraction of the height.
    pos = re.search(r"\\pos\(\d+,(\d+)\)", ws.path("clips/c/captions.ass").read_text())
    assert pos is not None
    caption_y = int(pos.group(1))

    def caption_band(at: float) -> int:
        raw = subprocess.run(
            [str(tools.ffmpeg), "-v", "error", "-ss", str(at), "-i", str(out), "-frames:v", "1",
             "-vf", "format=gray", "-f", "rawvideo", "pipe:1"],
            capture_output=True, check=True,
        ).stdout  # fmt: skip
        frame = np.frombuffer(raw, dtype=np.uint8).reshape(clip.height, clip.width)
        band = frame[caption_y - 20 : caption_y + 20]
        return int(((band > 230).sum(axis=1) > 0).sum() + (band < 25).sum() // 50)

    assert caption_band(1.6) > 5  # white text with a black outline on the grey frame
    assert caption_band(3.9) == 0  # after the last word lingers out: nothing there


def test_hook_is_drawn_at_the_top_of_shorts_even_without_words() -> None:
    from buckclips.config import load_settings

    caps = load_settings(environ={}, load_dotenv_file=False).captions
    plan = EditPlan.new(
        id="s01",
        format=ClipFormat.SHORT_9X16,
        segments=[TimeRange(start=10, end=20)],
        layout=Layout(kind="crop", crop_track=[CropKey(t=10, x=0.5)]),
        audio=AudioPlan(target_lufs=-14, true_peak_db=-1, lra=11),
        hook="He did NOT {see} that coming",
    )
    text = build_ass(plan, 1080, 1920, caps)
    assert text is not None and "Style: Hook," in text
    hook_line = next(line for line in text.splitlines() if ",Hook," in line)
    assert hook_line.startswith("Dialogue: 1,0:00:00.00,0:00:03.00,Hook")
    assert "He did NOT (see) that coming" in hook_line  # braces can't break the ASS
    caps.hook_s = 0
    assert build_ass(plan, 1080, 1920, caps) is None  # off, and no words: no file
    long_plan = plan.model_copy(update={"format": ClipFormat.LONG_16X9})
    caps.hook_s = 3
    assert build_ass(long_plan, 1920, 1080, caps) is None  # hooks are for shorts


# --- your own caption look: font, colours, size ----------------------------------------


def test_a_caption_look_overrides_the_style() -> None:
    from buckclips.models import CaptionLook
    from buckclips.render.captions import apply_look

    bold = STYLES["bold"]
    mine = apply_look(bold, CaptionLook(font="Poppins SemiBold", text="00ff88", accent="ff0000",
                                        outline="222222", size=1.5, uppercase=False))  # fmt: skip
    assert (mine.font, mine.text, mine.highlight, mine.outline_colour) == (
        "Poppins SemiBold", "00FF88", "FF0000", "222222")  # fmt: skip
    assert mine.size == pytest.approx(bold.size * 1.5) and not mine.uppercase
    assert apply_look(bold, None) is bold and apply_look(bold, CaptionLook()) == bold
    # Styles that box the active word take the accent for the box.
    assert apply_look(STYLES["punch"], CaptionLook(accent="0000FF")).word_box == "0000FF"
    # A style without a highlight gets one.
    assert apply_look(STYLES["clean"], CaptionLook(accent="00FF00")).highlight == "00FF00"

    plan = _caption_plan(_words(["no", "way"]), [TimeRange(start=9, end=12)])
    assert plan.captions is not None
    plan.captions.look = CaptionLook(font="Poppins SemiBold", text="00FF88", accent="FF0000")
    ass = build_ass(plan, 1080, 1920, _captions())
    assert ass is not None
    assert "Style: Main,Poppins SemiBold," in ass and f",{ass_colour('00FF88')}," in ass
    assert f"\\c{ass_colour('FF0000')}" in ass


@pytest.mark.parametrize("bad", [{"font": "Evil,Font"}, {"text": "red"}, {"size": 3}])
def test_a_caption_look_refuses_what_could_break_the_file(bad: dict[str, object]) -> None:
    from pydantic import ValidationError

    from buckclips.models import CaptionLook

    with pytest.raises(ValidationError):
        CaptionLook.model_validate(bad)
