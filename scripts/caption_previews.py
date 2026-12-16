"""Render a preview picture of every caption style for the web app's style gallery.

Each picture is one real frame from buckclips' own caption renderer (the same ASS
file and libass that burn captions into clips), drawn over a plain gradient, so the
gallery shows exactly what a clip will look like.

    uv run python scripts/caption_previews.py            # needs FFmpeg with libass
    uv run python scripts/caption_previews.py --ffmpeg /opt/homebrew/opt/ffmpeg-full/bin/ffmpeg

Writes ``web/public/captions/<style>.webp``. Run it again after changing a style in
``core/buckclips/render/captions.py``.
"""

from __future__ import annotations

import argparse
import subprocess
import tempfile
from pathlib import Path

from buckclips.config import load_settings
from buckclips.media import escape_filter_value, find_tools
from buckclips.models import (
    AudioPlan,
    CaptionPlan,
    ClipFormat,
    CropKey,
    EditPlan,
    Layout,
    TimeRange,
    Word,
)
from buckclips.render.captions import STYLES, build_ass, fonts_dir

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web" / "public" / "captions"
WIDTH, HEIGHT = 540, 960  # rendered at half of 1080x1920
# The gallery cards are 3:4: keep a 3:4 window around the captions (centred at 0.70 of
# the height on shorts) and scale it down.
CROP = "crop=324:432:108:456,scale=270:360"
SAMPLE = ["no", "way", "bro"]
ACTIVE = 1  # the highlighted word in the picture
# Purple glow fading to near black, like the gallery cards' background.
BACKGROUND = (
    f"gradients=s={WIDTH}x{HEIGHT}:c0=0x5b4a86:c1=0x0d0b12:"
    f"x0={WIDTH // 2}:y0={HEIGHT // 5}:x1={WIDTH // 2}:y1={HEIGHT}:speed=0:seed=7:n=2"
)


def sample_plan(style: str) -> EditPlan:
    words = [Word(start=i * 0.5, end=i * 0.5 + 0.45, text=f" {t}") for i, t in enumerate(SAMPLE)]
    return EditPlan.new(
        id="preview",
        format=ClipFormat.SHORT_9X16,
        segments=[TimeRange(start=0, end=2)],
        layout=Layout(kind="crop", crop_track=[CropKey(t=0, x=0.5)]),
        captions=CaptionPlan(style=style, words=words),
        audio=AudioPlan(target_lufs=-14, true_peak_db=-1, lra=11),
    )


def render(style: str, ffmpeg: str, tmp: Path) -> Path:
    settings = load_settings(user_config=Path("/nonexistent"), environ={}, load_dotenv_file=False)
    # A preview shows the style, centred in its card: no hook, no safe-zone shift.
    captions = settings.captions.model_copy(update={"hook_s": 0, "safe_zone": "none"})
    ass = build_ass(sample_plan(style), WIDTH, HEIGHT, captions)
    assert ass is not None
    ass_path = tmp / f"{style}.ass"
    ass_path.write_text(ass, encoding="utf-8")
    out = OUT / f"{style}.webp"
    subtitles = (
        f"subtitles=filename={escape_filter_value(str(ass_path))}"
        f":fontsdir={escape_filter_value(str(fonts_dir()))}"
    )
    at = ACTIVE * 0.5 + 0.2  # inside the active word
    subprocess.run(
        [ffmpeg, "-loglevel", "error", "-y", "-f", "lavfi", "-i", BACKGROUND,
         "-vf", f"{subtitles},{CROP}", "-ss", f"{at}", "-frames:v", "1",
         "-c:v", "libwebp", "-quality", "82", str(out)],
        check=True,
    )  # fmt: skip
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--ffmpeg", help="FFmpeg built with libass (default: the one buckclips uses)"
    )
    parser.add_argument("styles", nargs="*", help="Only these styles (default: all)")
    args = parser.parse_args()
    tools = find_tools()
    ffmpeg = str(args.ffmpeg or tools.ffmpeg)
    if not args.ffmpeg and not tools.has_libass:
        raise SystemExit("This FFmpeg has no libass; pass --ffmpeg (see buckclips doctor).")
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        for style in args.styles or list(STYLES):
            print(render(style, ffmpeg, Path(tmp)).relative_to(ROOT))


if __name__ == "__main__":
    main()
