"""Synthetic "gameplay stream" media with known highlights (ADR 0015).

The generated video has quiet background audio and calm motion, except during
``bursts``: loud tones plus heavy visual noise, which stand in for a clutch play.
A matching chat log spikes a few seconds after each burst, like real chat. Tests can
then assert that detection finds exactly the burst times, which is an objective
check that needs no copyrighted footage.
"""

from __future__ import annotations

import json
import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from buckclips.media import FFmpegTools, run_ffmpeg

DEFAULT_BURSTS: tuple[tuple[float, float], ...] = ((20.0, 24.0), (52.0, 55.0))


@dataclass(frozen=True)
class SynthSpec:
    """What to generate."""

    duration: float = 75.0
    bursts: Sequence[tuple[float, float]] = DEFAULT_BURSTS
    width: int = 1280
    height: int = 720
    fps: int = 30
    facecam: bool = True
    chat_lag_s: float = 4.0
    seed: int = 7
    chat_emotes: tuple[str, ...] = field(default=("KEKW", "POG", "OMEGALUL", "LUL"))


def _between_sum(bursts: Sequence[tuple[float, float]]) -> str:
    # Used inside single-quoted filter options, where commas don't split filters.
    return "+".join(f"between(t,{a:g},{b:g})" for a, b in bursts) or "0"


def make_stream(tools: FFmpegTools, out: Path, spec: SynthSpec = SynthSpec()) -> Path:
    """Render the synthetic stream to ``out`` (H.264 + AAC MP4).

    Visual layout: moving test pattern as "gameplay"; during bursts, temporal noise
    (high motion). With ``facecam``, a white-bordered dark box in the top-right
    corner mimics a webcam overlay frame (static border, the cue facecam detection
    looks for).
    """
    gate = _between_sum(spec.bursts)
    video = (
        f"testsrc2=s={spec.width}x{spec.height}:r={spec.fps}:d={spec.duration:g},"
        f"noise=alls=90:allf=t:enable='{gate}'"
    )
    if spec.facecam:
        cw, ch = spec.width // 4, spec.height // 4
        x, y = spec.width - cw - 16, 16
        # inner dark fill, then a 6 px white border: a typical streamer cam frame
        video += (
            f",drawbox=x={x}:y={y}:w={cw}:h={ch}:color=0x202020:t=fill"
            f",drawbox=x={x}:y={y}:w={cw}:h={ch}:color=white:t=6"
        )
    # Quiet noise floor everywhere; a loud 660 Hz tone only inside bursts.
    audio = (
        f"aevalsrc='0.02*(random(0)-0.5)+0.8*sin(2*PI*660*t)*({gate})':s=48000:d={spec.duration:g}"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(
        tools,
        [
            "-f", "lavfi", "-i", video,
            "-f", "lavfi", "-i", audio,
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-shortest", str(out),
        ],
    )  # fmt: skip
    return out


def make_chat(out: Path, spec: SynthSpec = SynthSpec()) -> Path:
    """Write a buckclips-JSONL chat log: ~0.5 msg/s baseline, ~8 msg/s after bursts."""
    rng = random.Random(spec.seed)
    rows: list[dict[str, object]] = []
    t = 0.0
    while t < spec.duration:
        t += rng.expovariate(0.5)
        rows.append({"t": round(t, 2), "author": f"viewer{rng.randint(1, 40)}", "text": "gg"})
    for start, end in spec.bursts:
        t = start + spec.chat_lag_s
        while t < end + spec.chat_lag_s + 2:
            t += rng.expovariate(8.0)
            emote = rng.choice(spec.chat_emotes)
            rows.append(
                {
                    "t": round(t, 2),
                    "author": f"viewer{rng.randint(1, 400)}",
                    "text": f"{emote} {emote}",
                    "emotes": [emote],
                }
            )
    rows = [r for r in rows if float(str(r["t"])) < spec.duration]
    rows.sort(key=lambda r: float(str(r["t"])))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return out
