"""End-to-end ingest of a synthetic local stream (needs ffmpeg)."""

from __future__ import annotations

import shutil
import wave
from pathlib import Path

import pytest

from buckclips.config import Settings, load_settings
from buckclips.ingest import INGEST_STAGES
from buckclips.media import find_tools
from buckclips.models import ChatLog, MediaFiles, SourceInfo, StageStatus
from buckclips.pipeline import read_model, run_pipeline
from buckclips.project import open_project
from buckclips.testing.synth import SynthSpec, make_chat, make_stream

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")

SPEC = SynthSpec(duration=30, bursts=((10.0, 13.0),), width=640, height=360)


@pytest.fixture(scope="module")
def synth_video(tmp_path_factory: pytest.TempPathFactory) -> Path:
    d = tmp_path_factory.mktemp("synth")
    return make_stream(find_tools(), d / "stream.mp4", SPEC)


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    return load_settings(
        overrides={"paths": {"workspace_root": str(tmp_path / "projects")}},
        user_config=tmp_path / "x",
        environ={},
        load_dotenv_file=False,
    )


def test_local_ingest_produces_audio_proxy_and_chat(
    synth_video: Path, settings: Settings, tmp_path: Path
) -> None:
    chat_file = make_chat(tmp_path / "chat.jsonl", SPEC)
    ws = open_project(str(synth_video), settings, chat_file=chat_file)
    records = run_pipeline(ws, settings, INGEST_STAGES)
    assert all(r.status is StageStatus.DONE for r in records.values())

    source = read_model(ws.path("source.json"), SourceInfo)
    assert source.download_mode == "local"
    assert source.duration == pytest.approx(30, abs=0.2)

    media = read_model(ws.path("media.json"), MediaFiles)
    assert media.render_source == str(synth_video.resolve())  # original, not copied
    with wave.open(str(ws.path(media.audio))) as wav:
        assert wav.getframerate() == 16000 and wav.getnchannels() == 1
        assert wav.getnframes() / 16000 == pytest.approx(30, abs=0.2)
    assert media.proxy_media is not None and media.proxy_media.video is not None
    assert media.proxy_media.video.height == 360

    chat = read_model(ws.path("chat.json"), ChatLog)
    assert chat.available and chat.source == "file:buckclips_jsonl"
    assert any("KEKW" in m.emotes or "POG" in m.emotes for m in chat.messages)

    # second run is fully cached
    again = run_pipeline(ws, settings, INGEST_STAGES)
    assert again == records


def test_no_chat_is_not_an_error(synth_video: Path, settings: Settings) -> None:
    ws = open_project(str(synth_video), settings, project_id="nochat")
    run_pipeline(ws, settings, INGEST_STAGES)
    chat = read_model(ws.path("chat.json"), ChatLog)
    assert not chat.available
    assert chat.note and "--chat" in chat.note


def test_sources_over_the_length_limit_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from buckclips.config import load_settings
    from buckclips.ingest import INGEST_STAGES, IngestError
    from buckclips.pipeline import PipelineError, run_pipeline
    from buckclips.project import open_project

    video = make_stream(find_tools(), tmp_path / "v.mp4", SynthSpec(duration=8, bursts=()))
    monkeypatch.chdir(tmp_path)
    settings = load_settings(
        overrides={
            "paths": {"workspace_root": str(tmp_path / "p"), "cache_dir": str(tmp_path)},
            "ingest": {"max_duration_min": 0.05},
        },
        user_config=tmp_path / "none",
        environ={},
        load_dotenv_file=False,
    )
    ws = open_project(str(video), settings)
    with pytest.raises(PipelineError) as err:
        run_pipeline(ws, settings, INGEST_STAGES[:1])
    assert isinstance(err.value.__cause__, IngestError)
    assert "limit" in err.value.__cause__.message
