"""Ingest pipeline stages: ``ingest.probe``, ``ingest.analysis``, ``ingest.chat``.

See docs/pipeline.md for each stage's inputs, outputs and failure behaviour.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from buckclips.ingest import clip_range, ytdlp
from buckclips.ingest.chat import ChatParseError, load_plugins, parse_chat_file
from buckclips.ingest.derive import extract_audio, make_proxy
from buckclips.ingest.errors import IngestError
from buckclips.media import find_tools, probe_media
from buckclips.models import ChatLog, MediaFiles, SourceInfo, SourceKind
from buckclips.pipeline import Stage, StageContext, read_model, write_model

log = logging.getLogger(__name__)

SOURCE_JSON = "source.json"
MEDIA_JSON = "media.json"
CHAT_JSON = "chat.json"
CHAT_IMPORT = "inputs/chat_import"  # user-supplied chat file, copied in by the front-end
AUDIO_WAV = "media/audio.wav"
PROXY_MP4 = "media/proxy.mp4"


def is_local_source(source: str) -> bool:
    """True for an existing local file path (anything else is treated as a URL)."""
    return "://" not in source and Path(source).expanduser().is_file()


def _run_probe(ctx: StageContext) -> None:
    source = ctx.workspace.load_manifest().source
    if not source:
        raise IngestError("project has no source recorded")
    settings = ctx.settings

    if is_local_source(source):
        path = Path(source).expanduser().resolve()
        info = probe_media(find_tools(settings.paths.ffmpeg, settings.paths.ffprobe), path)
        if info.main_audio() is None:
            raise IngestError(f"{path.name} has no audio track; buckclips needs audio.")
        result = SourceInfo.new(
            kind=SourceKind.LOCAL,
            input=str(path),
            platform="local",
            title=path.stem,
            duration=info.duration,
            download_mode="local",
        )
    else:
        ctx.progress(None, "fetching metadata")
        meta = ytdlp.extract_metadata(source, settings)
        mode = settings.ingest.download_mode
        if mode == "auto":
            long = float(meta["duration"]) > settings.ingest.staged_threshold_min * 60
            mode = "staged" if long else "full"
        result = ytdlp.source_info_from_metadata(source, meta, mode)
    result = clip_range.apply(result, clip_range.resolve(settings, result.duration))
    limit = settings.ingest.max_duration_min
    if limit and result.duration > limit * 60:
        # Checked before any download, so a too-long source costs nothing.
        raise IngestError(
            f"This video is {result.duration / 60:.0f} minutes long; the limit here is "
            f"{limit:g} minutes.",
            hint="Clip only part of it (--from/--to), trim it first, or raise "
            "`ingest.max_duration_min`.",
        )
    write_model(ctx.workspace.path(SOURCE_JSON), result)


def _run_analysis(ctx: StageContext) -> None:
    settings = ctx.settings
    ws = ctx.workspace
    source = read_model(ws.path(SOURCE_JSON), SourceInfo)
    part = source.clip_range  # only this part of the video, when set (ADR 0039)
    tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    media_dir = ws.path("media")
    media_dir.mkdir(parents=True, exist_ok=True)

    def dl_progress(fraction: float | None, message: str, lo: float, hi: float) -> None:
        ctx.progress(None if fraction is None else lo + (hi - lo) * fraction, message)

    if source.download_mode in ("local", "full"):
        if source.kind is SourceKind.LOCAL:
            full = Path(source.input)
            render_source = str(full)  # absolute; never copy a user's multi-GB file
        else:
            files = ytdlp.download(
                source.input,
                settings,
                format_spec=ytdlp.video_format(settings.ingest.max_height),
                out_template=media_dir / "source.%(ext)s",
                progress=lambda f, m: dl_progress(f, m, 0.0, 0.7),
                label="downloading video",
            )
            full = files[0]
            render_source = full.relative_to(ws.root).as_posix()
        info = probe_media(tools, full)
        ctx.progress(0.75, "extracting audio")
        extract_audio(tools, full, ws.path(AUDIO_WAV), info, part)
        proxy_info = None
        if info.video is not None:
            ctx.progress(0.85, "making analysis proxy")
            make_proxy(tools, full, ws.path(PROXY_MP4), info,
                       height=settings.ingest.proxy_height, part=part)  # fmt: skip
            proxy_info = probe_media(tools, ws.path(PROXY_MP4))
        media = MediaFiles.new(
            audio=AUDIO_WAV,
            proxy=PROXY_MP4 if proxy_info else None,
            render_source=render_source,
            source_media=info,
            proxy_media=proxy_info,
            render_offset=part.start if part is not None else 0.0,
        )
    else:  # staged: audio + small video only; full-quality ranges come after detection
        # A small part of a long video is fetched on its own: both downloads are cut by
        # FFmpeg at the same requested times, so audio and proxy share project time.
        # That runs at about real time, so for a bigger part the whole low-res audio
        # and video are faster (48 s for a 106-minute podcast) and the part is cut
        # here (ADR 0039).
        whole = source.full_duration or source.duration
        ranged = (
            part is not None and part.end - part.start <= settings.ingest.ranged_part_max * whole
        )
        only = [(part.start, part.end)] if ranged and part is not None else None
        cut = None if ranged else part
        audio_files = ytdlp.download(
            source.input,
            settings,
            format_spec=ytdlp.AUDIO_FORMAT,
            out_template=media_dir / "audio_src.%(ext)s",
            ranges=only,
            merge_format=None,
            progress=lambda f, m: dl_progress(f, m, 0.0, 0.4),
            label="downloading audio",
        )
        audio_src = audio_files[0]
        extract_audio(tools, audio_src, ws.path(AUDIO_WAV), probe_media(tools, audio_src), cut)
        audio_src.unlink(missing_ok=True)
        proxy_files = ytdlp.download(
            source.input,
            settings,
            format_spec=ytdlp.proxy_format(settings.ingest.proxy_height),
            out_template=media_dir / "proxy_src.%(ext)s",
            ranges=only,
            merge_format=None,
            progress=lambda f, m: dl_progress(f, m, 0.45, 0.9),
            label="downloading analysis video",
        )
        if cut is None:
            # The platform's low-res rendition is already a fine proxy; just give it a
            # stable name instead of spending time re-encoding hours of video.
            proxy_path = ws.path("media/proxy" + proxy_files[0].suffix)
            proxy_files[0].replace(proxy_path)
        else:
            ctx.progress(0.92, "cutting the part to analyse")
            proxy_path = ws.path(PROXY_MP4)
            make_proxy(tools, proxy_files[0], proxy_path, probe_media(tools, proxy_files[0]),
                       height=settings.ingest.proxy_height, part=cut)  # fmt: skip
            proxy_files[0].unlink(missing_ok=True)
        media = MediaFiles.new(
            audio=AUDIO_WAV,
            proxy=proxy_path.relative_to(ws.root).as_posix(),
            render_source=None,
            proxy_media=probe_media(tools, proxy_path),
        )
    write_model(ws.path(MEDIA_JSON), media)


def _run_chat(ctx: StageContext) -> None:
    ws = ctx.workspace
    source = read_model(ws.path(SOURCE_JSON), SourceInfo)
    out = ws.path(CHAT_JSON)

    imported = ws.path(CHAT_IMPORT)
    if imported.exists():
        try:
            fmt, messages = parse_chat_file(imported)
        except (ChatParseError, ValueError) as exc:
            raise IngestError(f"Could not read the chat file: {exc}") from exc
        messages = clip_range.shift_chat(messages, source.clip_range)
        write_model(out, ChatLog.new(available=bool(messages), source=f"file:{fmt}",
                                     messages=messages))  # fmt: skip
        return

    for plugin in load_plugins(ctx.settings):
        try:
            if not plugin.supports(source):
                continue
            ctx.progress(None, f"fetching chat ({plugin.name})")
            workdir = ws.path("media")
            workdir.mkdir(parents=True, exist_ok=True)
            messages = plugin.fetch(source, ctx.settings, workdir)
        except Exception as exc:  # isolation: chat is optional (ADR 0008)
            ctx.warn(f"chat source '{plugin.name}' failed: {exc}; continuing without chat")
            continue
        messages = clip_range.shift_chat(messages, source.clip_range)
        if messages:
            note = "experimental fetcher" if plugin.experimental else None
            write_model(out, ChatLog.new(available=True, source=plugin.name, note=note,
                                         messages=messages))  # fmt: skip
            return

    write_model(
        out,
        ChatLog.new(
            available=False,
            source="none",
            note="No chat replay available. Import one with --chat <file> for better "
            "highlight detection.",
        ),
    )


PROBE = Stage(name="ingest.probe", run=_run_probe, outputs=(SOURCE_JSON,),
              config_sections=("ingest",))  # fmt: skip
ANALYSIS = Stage(
    name="ingest.analysis",
    run=_run_analysis,
    inputs=(SOURCE_JSON,),
    outputs=(MEDIA_JSON, AUDIO_WAV),
    config_sections=("ingest", "paths"),
)
CHAT = Stage(
    name="ingest.chat",
    run=_run_chat,
    inputs=(SOURCE_JSON, CHAT_IMPORT),
    outputs=(CHAT_JSON,),
    config_sections=("chat",),
)

INGEST_STAGES = (PROBE, ANALYSIS, CHAT)


def import_chat_file(workspace_root: Path, chat_file: Path) -> None:
    """Copy a user's chat file into the workspace so it is part of the cache key."""
    dst = workspace_root / CHAT_IMPORT
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(chat_file, dst)
