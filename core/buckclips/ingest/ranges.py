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
from collections.abc import Callable
from pathlib import Path

import numpy as np

from buckclips.ingest import ytdlp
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


def _scaled_progress(
    ctx: StageContext, i: int, total: int, clip_id: str
) -> Callable[[float | None, str], None]:
    def report(fraction: float | None, message: str) -> None:
        ctx.progress(None if fraction is None else (i + fraction) / total, f"{message} ({clip_id})")

    return report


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
        duration = media.source_media.duration if media.source_media else source.duration
        for entry in index.plans:
            result.clips[entry.id] = RangeFile(path=media.render_source, offset=0.0, start=0.0,
                                               end=duration)  # fmt: skip
        write_model(out_path, result)
        return

    tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    ranges_dir = ws.path(RANGES_DIR)
    ranges_dir.mkdir(parents=True, exist_ok=True)
    pad = settings.ingest.range_padding_s
    total = max(1, len(index.plans))
    for i, entry in enumerate(index.plans):
        plan = read_model(ws.path(entry.path), EditPlan)
        span = plan.span
        old = previous.clips.get(entry.id) if previous else None
        if old is not None and old.covers(span) and ws.path(old.path).exists():
            result.clips[entry.id] = old  # an edit inside the padding needs no new fetch
            continue
        a = max(0.0, span.start - pad)
        b = min(source.duration, span.end + pad)
        for stale in ranges_dir.glob(f"{entry.id}.*"):
            stale.unlink()  # yt-dlp would otherwise skip the "already downloaded" file
        files = ytdlp.download(
            source.input,
            settings,
            format_spec=ytdlp.video_format(settings.ingest.max_height),
            out_template=ranges_dir / f"{entry.id}.%(ext)s",
            ranges=[(a, b)],
            progress=_scaled_progress(ctx, i, total, entry.id),
            label="downloading clip range",
        )
        file = files[0]
        info = probe_media(tools, file)
        offset, aligned = align_range_file(tools, ws.path(media.audio), file, a)
        if not aligned:
            ctx.warn(
                f"{entry.id}: could not align the downloaded range by audio; cuts may be "
                "off by a few seconds"
            )
        result.clips[entry.id] = RangeFile(
            path=str(file.relative_to(ws.root)),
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
