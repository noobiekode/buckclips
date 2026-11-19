# Deployment

> Local Mac and Linux setups are documented with v0.1. Docker and NVIDIA setups come in Phase B.

## Local macOS (Apple Silicon), recommended

```bash
brew install uv ffmpeg-full deno
```

- **`ffmpeg-full`** includes libass for captions. Homebrew's plain `ffmpeg` does not ([ADR 0019](decisions/0019-ffmpeg-build-requirements.md)).
- **`deno`** is the JavaScript runtime yt-dlp needs for full YouTube support.

## Local Linux

Install `ffmpeg` (with libass; most distro builds include it) and `uv`. For NVIDIA GPUs, use `--extra cuda`.
