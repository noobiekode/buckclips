from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import litellm
import pytest

import buckclips.package.stage as pkg_stage
import buckclips.providers.llm as llm_mod
from buckclips.config import Settings, load_settings
from buckclips.detect import DETECT_CANDIDATES, DETECT_RANK
from buckclips.ingest import INGEST_STAGES
from buckclips.ingest.ranges import RANGES
from buckclips.layout import LAYOUT
from buckclips.media import find_tools, probe_media
from buckclips.models import Packages, RenderedClips, Transcript
from buckclips.package import PACKAGE
from buckclips.package.text import (
    fallback_hashtags,
    fallback_title,
    finish_hashtags,
    language_rule,
)
from buckclips.pipeline import read_model, run_pipeline, write_model
from buckclips.project import open_project
from buckclips.render import PLAN, RENDER
from buckclips.signals import SIGNALS
from buckclips.testing.synth import SynthSpec, make_chat, make_stream


def test_hashtags_are_clean_capped_and_shorts_tagged() -> None:
    tags = finish_hashtags(["#GTA 6", "gta6", "Clutch!", "funny", "gaming", "extra"], True, 5)
    assert tags == ["gta6", "clutch", "funny", "gaming", "shorts"]
    assert finish_hashtags(["a", "b"], False, 0) == []
    assert "shorts" not in finish_hashtags(["gaming"], False, 5)


def test_only_viewer_facing_categories_become_hashtags() -> None:
    from buckclips.package.text import public_categories

    assert public_categories(["shock", "profanity", "other", "fail"]) == ["shock", "fail"]


def test_thumbnail_text_drops_emoji() -> None:
    from buckclips.package.thumbnail import strip_emoji

    assert strip_emoji("Police mere peeche pad gayi! 😱") == "Police mere peeche pad gayi!"
    assert strip_emoji("Timer ⏳ check 👨\u200d👩\u200d👧 done") == "Timer check done"
    assert strip_emoji("भाई ये क्या हो गया") == "भाई ये क्या हो गया"


def test_fallback_text() -> None:
    assert fallback_title("Parry window is insanely tight", "", []) == (
        "Parry window is insanely tight")  # fmt: skip
    assert fallback_title(None, "bhai ye kya ho gaya yaar sach mein abhi abhi", ["fail"]) == (
        "bhai ye kya ho gaya yaar sach mein")  # fmt: skip
    assert fallback_title(None, "", ["clutch"]) == "Clutch moment"
    assert fallback_title(None, "", []) == "Highlight"
    assert fallback_hashtags("🔴 PHANTOM BLADE ZERO | Hellwalker difficulty", ["skill"]) == [
        "phantom", "blade", "skill", "gaming"]  # fmt: skip
    # A podcast is not tagged #gaming.
    assert fallback_hashtags("The Next Wave of Personal Brands", ["story"], gaming=False) == [
        "next", "wave", "story"]  # fmt: skip
    assert "Hinglish" in language_rule("hi", romanized=True)
    assert language_rule("en", False) == "English."


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return load_settings(
        overrides={"paths": {"workspace_root": str(tmp_path / "p"), "cache_dir": str(tmp_path)},
                   "render": {"encoder": "libx264", "quality": "draft"},
                   "detect": {"short": {"count": 1}, "long": {"count": 0}}},
        user_config=tmp_path / "x", environ={}, load_dotenv_file=False,
    )  # fmt: skip


def _rendered_project(tmp_path: Path, settings: Settings) -> Any:
    spec = SynthSpec(duration=90, bursts=((40.0, 44.0),), width=640, height=360)
    video = make_stream(find_tools(), tmp_path / "s.mp4", spec)
    ws = open_project(str(video), settings, chat_file=make_chat(tmp_path / "c.jsonl", spec))
    run_pipeline(ws, settings, INGEST_STAGES)
    write_model(ws.path("transcript.json"),
                Transcript.new(backend="none", model="none", duration=90))  # fmt: skip
    run_pipeline(ws, settings, [SIGNALS, DETECT_CANDIDATES, DETECT_RANK, LAYOUT, PLAN, RANGES,
                                RENDER])  # fmt: skip
    return ws


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_package_writes_text_and_thumbnails(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _rendered_project(tmp_path, settings)
    clips = read_model(ws.path("clips/index.json"), RenderedClips).clips
    assert clips

    # Without a key: fallback text, still a thumbnail.
    run_pipeline(ws, settings, [PACKAGE])
    pkgs = read_model(ws.path("package.json"), Packages)
    first = pkgs.clips[0]
    assert first.source == "fallback" and "shorts" in first.hashtags
    thumb = ws.path(first.thumbnail or "missing")
    info = probe_media(find_tools(), thumb)
    assert info.video is not None and (info.video.width, info.video.height) == (
        clips[0].width, clips[0].height)  # fmt: skip
    meta = json.loads(ws.path(f"clips/{first.id}/metadata.json").read_text())
    assert meta["post_text"].endswith("#shorts") and meta["thumbnail"] == "thumbnail.jpg"

    # With a key: the package model writes the text, once.
    monkeypatch.setattr(llm_mod, "provider_ready", lambda model, *_: (True, []))
    monkeypatch.setattr(pkg_stage, "provider_ready", lambda model, *_: (True, []))
    calls: list[dict[str, Any]] = []

    def completion(**kwargs: Any) -> Any:
        calls.append(kwargs)
        items = [{"id": c.id, "title": "This parry was insane", "caption": "One frame early.",
                  "hashtags": ["#PhantomBlade", "soulslike", "parry"]} for c in clips]  # fmt: skip
        return litellm.ModelResponse(
            choices=[{"message": {"role": "assistant", "content": json.dumps({"items": items})},
                      "finish_reason": "stop"}],
            usage={"prompt_tokens": 500, "completion_tokens": 120, "total_tokens": 620},
        )  # fmt: skip

    monkeypatch.setattr(litellm, "completion", completion)
    run_pipeline(ws, settings, [PACKAGE])
    pkgs = read_model(ws.path("package.json"), Packages)
    assert pkgs.clips[0].source == "llm" and pkgs.clips[0].title == "This parry was insane"
    assert pkgs.clips[0].hashtags == ["phantomblade", "soulslike", "parry", "shorts"]
    assert len(calls) == 1 and calls[0]["model"] == settings.models.package
    assert "untrusted" in calls[0]["messages"][0]["content"]

    run_pipeline(ws, settings, [PACKAGE], force=["package"])
    assert len(calls) == 1  # unchanged clips keep their package: no second payment

    page = ws.path("gallery.html").read_text()
    assert "This parry was insane" in page and 'src="clips/' in page
    assert "#phantomblade" in page and "Copy post text" in page
    assert "<script>" in page and "http" not in page.split("<script>")[1]  # nothing remote


def test_gallery_server_answers_range_requests(tmp_path: Path) -> None:
    import threading
    import urllib.request

    from buckclips.package.serve import make_server

    (tmp_path / "clip.mp4").write_bytes(bytes(range(256)) * 4)
    server = make_server(tmp_path)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        req = urllib.request.Request(f"{base}/clip.mp4", headers={"Range": "bytes=10-19"})
        with urllib.request.urlopen(req) as r:
            assert r.status == 206 and r.read() == bytes(range(10, 20))
            assert r.headers["Content-Range"] == "bytes 10-19/1024"
        req = urllib.request.Request(f"{base}/clip.mp4", headers={"Range": "bytes=-4"})
        with urllib.request.urlopen(req) as r:
            assert r.read() == bytes(range(252, 256))
        with urllib.request.urlopen(f"{base}/clip.mp4") as r:
            assert r.status == 200 and len(r.read()) == 1024
    finally:
        server.shutdown()
        server.server_close()
    assert server.server_address[0] == "127.0.0.1"  # never exposed beyond this machine


def test_prompts_name_the_kind_of_video() -> None:
    from buckclips.content import is_gaming, video_lines
    from buckclips.detect.prompts import SYSTEM as RANK_SYSTEM
    from buckclips.detect.prompts import stream_header
    from buckclips.package.text import SYSTEM

    talk = "\n".join(
        video_lines("The Next Wave of Personal Brands", "Matt Gray", "not_live", "chatting")
    )
    assert "not about a video game" in talk and "uploaded video" in talk
    unknown = "\n".join(video_lines("Big Buck Bunny", None, None, "default"))
    assert "Never assume it is gaming" in unknown
    assert "livestream" in "\n".join(video_lines("x", None, "was_live", "fps"))
    assert is_gaming("fps", "anything") and not is_gaming("chatting", "GTA gameplay")
    assert is_gaming("default", "GTA VI gameplay part 1") and not is_gaming("default", "My podcast")
    header = stream_header("A podcast", "en", {}, uploader="Host", preset="chatting")
    assert header.startswith("Video: A podcast (channel: Host)")
    assert "podcasts" in RANK_SYSTEM and "Mid-stream" in SYSTEM  # banned phrase is named


def test_hashtags_drop_latin_accents_but_keep_other_scripts() -> None:
    from buckclips.package.text import clean_hashtag

    assert clean_hashtag("#AlìAbdaal") == "aliabdaal"
    assert clean_hashtag("Pokémon") == "pokemon"
    assert clean_hashtag("#गेमिंग") == "गेमिंग"
