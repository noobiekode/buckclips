"""The ``ingest.ranges`` stage: full-quality media for each plan (ADR 0007, 0023).

For local files and full downloads every plan renders from the one source file.

In staged mode only each plan's range (padded by ``ingest.range_padding_s``) is
downloaded. yt-dlp cuts ranges at keyframes with stream copy, so a file's first
frame can be several seconds before the requested start, and nothing reliable says
by how much. We measure it instead: a short stretch of the downloaded audio is
cross-correlated against the analysis audio around the requested start. Audio
alignment is exact to a sample and works whatever the container or keyframe layout.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from buckclips.ingest import clip_range, ytdlp
from buckclips.ingest.errors import IngestError
from buckclips.media import FFmpegTools, find_tools, probe_media
from buckclips.models import (
    EditPlan,
    MediaFiles,
    PlanIndex,
    RangeFile,
    RenderSources,
    SourceInfo,
)
from buckclips.pipeline import Stage, StageContext, read_model, write_model
from buckclips.transcribe.audio import load_wav

RANGES_JSON = "ranges.json"
RANGES_DIR = "media/ranges"
_SR = 16000
_SNIPPET_AT_S = 1.0  # skip the first second: a cut can start mid-frame in audio too
_SNIPPET_S = 12.0
_SEARCH_S = 20.0  # keyframe intervals are 2-10 s on streaming platforms
# Normalised correlation peak needed to trust an alignment. Re-encoded copies of the
# same audio score ~0.9; unrelated audio ~0.1.
_MIN_CONFIDENCE = 0.5


def _decode_audio(tools: FFmpegTools, path: Path, start: float, length: float) -> np.ndarray:
    cmd = [
        str(tools.ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error",
        "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(path),
        "-vn", "-ac", "1", "-ar", str(_SR), "-f", "s16le", "pipe:1",
    ]  # fmt: skip
    proc = subprocess.run(cmd, capture_output=True, check=False)
    return np.frombuffer(proc.stdout, dtype="<i2").astype(np.float64) / 32768.0


def find_offset(
    reference: np.ndarray, snippet: np.ndarray, search_start: int
) -> tuple[float, float]:
    """Best match of ``snippet`` inside ``reference`` by normalised cross-correlation.

    Args:
        reference: Analysis audio around the expected position (16 kHz mono).
        snippet: Audio from the downloaded file.
        search_start: Sample index of ``reference[0]`` in the whole analysis audio.

    Returns:
        ``(position_s, confidence)``: source time where the snippet starts, and the
        normalised correlation (0..1) at that position.
    """
    n, m = reference.size, snippet.size
    if m == 0 or n < m:
        return search_start / _SR, 0.0
    snippet = snippet - snippet.mean()
    size = 1 << int(np.ceil(np.log2(n + m)))
    # Correlation via FFT: O(n log n) instead of O(n*m) for a ~50 s search window.
    corr = np.fft.irfft(np.fft.rfft(reference, size) * np.conj(np.fft.rfft(snippet, size)), size)
    corr = corr[: n - m + 1]
    # Normalise by each window's energy so loud passages don't win by volume alone.
    csum = np.concatenate([[0.0], np.cumsum(reference)])
    csq = np.concatenate([[0.0], np.cumsum(reference**2)])
    win_sum = csum[m:] - csum[:-m]
    win_energy = np.maximum(csq[m:] - csq[:-m] - win_sum**2 / m, 1e-12)
    ncc = corr / (np.sqrt(win_energy) * np.linalg.norm(snippet) + 1e-12)
    lag = int(np.argmax(ncc))
    return (search_start + lag) / _SR, float(ncc[lag])


def align_range_file(
    tools: FFmpegTools, analysis_wav: Path, file: Path, requested_start: float
) -> tuple[float, bool]:
    """Source time at the file's time 0.

    Returns:
        ``(offset, aligned)``. When the match is not convincing (e.g. silence),
        ``offset`` is ``requested_start`` and ``aligned`` is False.
    """
    snippet = _decode_audio(tools, file, _SNIPPET_AT_S, _SNIPPET_S)
    samples, sr = load_wav(analysis_wav)
    if sr != _SR or snippet.size < _SR:
        return requested_start, False
    lo = max(0, int((requested_start - _SEARCH_S) * _SR))
    hi = min(samples.size, int((requested_start + _SEARCH_S + _SNIPPET_AT_S + _SNIPPET_S) * _SR))
    reference = np.asarray(samples[lo:hi], dtype=np.float64) / 32768.0
    position, confidence = find_offset(reference, snippet, lo)
    if confidence < _MIN_CONFIDENCE:
        return requested_start, False
    return round(position - _SNIPPET_AT_S, 4), True


def match_sections(files: list[Path], wanted: list[tuple[str, float, float]]) -> dict[str, Path]:
    """Give each clip its downloaded section and rename it ``<clip id>.<ext>``.

    yt-dlp names sections by their start (``section-<start>.<ext>``), so each file is
    matched to the clip whose range starts there.

    Raises:
        IngestError: A clip's range is missing from the download.
    """
    starts: list[tuple[float, Path]] = []
    for f in files:
        try:
            starts.append((float(f.stem.removeprefix("section-")), f))
        except ValueError:
            continue
    out: dict[str, Path] = {}
    for clip_id, a, _b in wanted:
        near = [(abs(start - a), f) for start, f in starts if abs(start - a) < 0.5]
        if not near:
            raise IngestError(f"the download of clip {clip_id}'s range is missing")
        f = min(near, key=lambda t: t[0])[1]
        target = f.with_name(f"{clip_id}{f.suffix}")
        if f != target:
            # Two clips can start at the same second (overlapping picks): copy, don't move.
            if any(other is f for other in out.values()):
                import shutil

                shutil.copyfile(f, target)
            else:
                f.replace(target)
                starts = [(st, target if p == f else p) for st, p in starts]
        out[clip_id] = target
    return out


def _run(ctx: StageContext) -> None:
    ws = ctx.workspace
    settings = ctx.settings
    source = read_model(ws.path("source.json"), SourceInfo)
    media = read_model(ws.path("media.json"), MediaFiles)
    index = read_model(ws.path("plans/index.json"), PlanIndex)
    out_path = ws.path(RANGES_JSON)
    previous = read_model(out_path, RenderSources) if out_path.exists() else None
    result = RenderSources.new()

    if media.render_source is not None:
        # Clipping only part of the file (ADR 0039): project time 0 is render_offset
        # seconds into it, and the project ends where the part ends.
        full = media.source_media.duration if media.source_media else source.duration
        duration = min(source.duration, full - media.render_offset)
        for entry in index.plans:
            result.clips[entry.id] = RangeFile(path=media.render_source,
                                               offset=-media.render_offset, start=0.0,
                                               end=duration)  # fmt: skip
        write_model(out_path, result)
        return

    tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    ranges_dir = ws.path(RANGES_DIR)
    ranges_dir.mkdir(parents=True, exist_ok=True)
    pad = settings.ingest.range_padding_s
    # Which clips need a new range: an edit inside the padding needs no new fetch.
    wanted: list[tuple[str, float, float]] = []
    for entry in index.plans:
        plan = read_model(ws.path(entry.path), EditPlan)
        span = plan.span
        old = previous.clips.get(entry.id) if previous else None
        if old is not None and old.covers(span) and ws.path(old.path).exists():
            result.clips[entry.id] = old
            continue
        wanted.append((entry.id, max(0.0, span.start - pad), min(source.duration, span.end + pad)))
    for clip_id, _a, _b in wanted:
        for stale in ranges_dir.glob(f"{clip_id}.*"):
            stale.unlink()  # yt-dlp would otherwise skip the "already downloaded" file
    if wanted:
        # One yt-dlp call for every range: YouTube is asked once for the page and the
        # player, not once per clip. Per-clip calls (18 in a row) tripped YouTube's
        # "confirm you're not a bot" check in testing.
        ctx.progress(0.0, f"downloading {len(wanted)} clip ranges")
        shift = clip_range.offset(source)
        files = ytdlp.download(
            source.input,
            settings,
            format_spec=ytdlp.video_format(settings.ingest.max_height),
            out_template=ranges_dir / "section-%(section_start)s.%(ext)s",
            # Asked for in the original video's time; aligned back to project time below.
            ranges=[(a + shift, b + shift) for _id, a, b in wanted],
            progress=lambda f, m: ctx.progress(f, m),
            label=f"downloading {len(wanted)} clip ranges",
        )
        by_clip = match_sections(files, [(cid, a + shift, b + shift) for cid, a, b in wanted])
    total = max(1, len(wanted))
    for i, (clip_id, a, _b) in enumerate(wanted):
        ctx.progress(i / total, f"aligning {clip_id}")
        file = by_clip[clip_id]
        info = probe_media(tools, file)
        offset, aligned = align_range_file(tools, ws.path(media.audio), file, a)
        if not aligned:
            ctx.warn(
                f"{clip_id}: could not align the downloaded range by audio; cuts may be "
                "off by a few seconds"
            )
        result.clips[clip_id] = RangeFile(
            path=file.relative_to(ws.root).as_posix(),
            offset=offset,
            start=offset,
            end=offset + info.duration,
            aligned=aligned,
        )

    keep = {Path(r.path).name for r in result.clips.values()}
    for stale in ranges_dir.iterdir():
        if stale.is_file() and stale.name not in keep:
            stale.unlink()
    write_model(out_path, result)


RANGES = Stage(
    name="ingest.ranges",
    run=_run,
    inputs=("source.json", "media.json", "plans"),
    outputs=(RANGES_JSON,),
    config_sections=("ingest",),
)
