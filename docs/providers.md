# AI and transcription providers

> Filled in with milestones A3 (transcription) and A6 (LLM providers).

## LLM providers

buckclips calls LLMs through [LiteLLM](https://docs.litellm.ai/docs/providers), so any provider LiteLLM supports works once you set its key and model strings. Models are chosen **by role**:

| Role | Used for | Default class |
|---|---|---|
| `bulk` | Scoring many transcript windows | Fast, cheap (Haiku class) |
| `rank` | Final comparative ranking of candidates | Strong (Sonnet class) |
| `vision` | Reviewing frames of top candidates | Strong, with vision support (Sonnet class) |
| `package` | Titles, captions, hashtags | Fast, cheap (Haiku class) |

## Transcription backends

| Backend | Best for | Install |
|---|---|---|
| `mlx` (mlx-whisper) | Apple Silicon Macs | `--extra mac` |
| `faster-whisper` | NVIDIA GPUs and CPU | `--extra cuda` / `--extra cpu` |
| `api` | No local compute; hosted Whisper via LiteLLM | included |
