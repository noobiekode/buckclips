# AI and transcription providers

## LLM providers

buckclips calls LLMs through [LiteLLM](https://docs.litellm.ai/docs/providers), so any provider LiteLLM supports works once you set its key and model strings. Models are chosen **by role**:

| Role | Used for | Default class |
|---|---|---|
| `bulk` | Scoring many transcript windows | Fast, cheap (Haiku class) |
| `rank` | Final comparative ranking of candidates | Strong (Sonnet class) |
| `vision` | Reviewing frames of top candidates | Strong, with vision support (Sonnet class) |
| `package` | Titles, captions, hashtags; romanizing Hindi captions | Fast, cheap (Haiku class) |

### Choosing models

Defaults live in `core/buckclips/defaults.toml`. Override them in `buckclips.toml`:

```toml
[models]
bulk = "anthropic/claude-haiku-5-5"
rank = "anthropic/claude-sonnet-5-5"
vision = "anthropic/claude-sonnet-5-5"   # must support images
package = "anthropic/claude-haiku-5-5"
```

You can also set them in `.env` with `BUCKCLIPS_MODELS__RANK=...`. Any [LiteLLM model string](https://docs.litellm.ai/docs/providers) works: OpenAI, Gemini, Groq, OpenRouter, or a local model (see below). Mixing providers is fine, for example a local model for `bulk` and Claude for `rank`.

### Free local AI

buckclips can pick and title clips with a model running on your own computer: no key, no cost, and nothing leaves your machine. It works with [Ollama](https://ollama.com), [LM Studio](https://lmstudio.ai), and any server that speaks the OpenAI API (vLLM, llama.cpp's `llama-server`, LocalAI, …).

**Quickest way, with Ollama:**

1. Install Ollama from [ollama.com/download](https://ollama.com/download) and start it.
2. Get a model for text and one that can see pictures (for the frame review):

   ```bash
   ollama pull qwen3:8b      # text: scoring, ranking, titles (about 5 GB)
   ollama pull gemma3:4b     # vision: checks frames for menus and lobbies (about 3 GB)
   ```

3. In the web app, open **Settings → Free local AI**. It finds your models; pick a text model and a vision model, press **Test** to see that it answers, then **Use these models**.

Or in `buckclips.toml`:

```toml
[models]
bulk = "ollama_chat/qwen3:8b"
rank = "ollama_chat/qwen3:8b"
package = "ollama_chat/qwen3:8b"
vision = "ollama_chat/gemma3:4b"
```

| Server | Model string | Usual address |
|---|---|---|
| Ollama | `ollama_chat/<model>` | `http://localhost:11434` |
| LM Studio | `lm_studio/<model>` | `http://localhost:1234/v1` |
| Any OpenAI-compatible server | `hosted_vllm/<model>` | set `local.api_base` |

Settings (`[local]`):

- `api_base`: the server's address when it isn't the usual one (another computer on your network, a different port). `OLLAMA_API_BASE` works too.
- `api_base_kind`: which kind of server `api_base` is (`ollama`, or `openai` for LM Studio and other OpenAI-compatible servers), so it doesn't redirect the other kind. The Settings page saves it for you; empty means `api_base` applies to any local server.
- `context_tokens` (default 16384): the context window asked of Ollama models. Ollama's own default is only a few thousand tokens and would cut buckclips' prompts off silently.
- `timeout_s` (default 900): the longest wait for one reply. Local models on a laptop can take minutes.
- A server that checks an API key reads it from `LOCAL_LLM_API_KEY`.

Good to know:

- **Free.** Local models count as $0 in the cost estimate and the spend cap, and Settings shows "Free" for an hour of video.
- **Ready** means the server answers; `buckclips doctor` checks it. If the server isn't running, clips are still found from signals, as without a key, and buckclips asks the model again on the next run of that video. Stopping the server later never redoes clips that are already finished.
- **Answers in the right shape.** Ollama is held to each reply's JSON Schema with every field required, so even small models return usable scores, hooks and reasons instead of `{}` or empty fields.
- **Quality and speed.** Tested with `gemma3:4b` on an Apple Silicon Mac: ranking a 10-minute video (scoring, comparing, frame review) took about 1–2 minutes, at $0. Small models pick clips noticeably less well than Claude or Gemini and sometimes rank only a few of the candidates; an hour-long stream takes several minutes. Bigger models (14B–32B) close much of the gap if your computer has the memory. You can mix: a local model for `bulk` and `package` (most of the calls), and a hosted model for `rank`.
- **Vision** needs a model that can see pictures (gemma3, qwen2.5vl, llava, llama3.2-vision, minicpm-v). Without one, keep a hosted model for `vision`, or turn the frame review off with `detect.rank.vision = false`.

**No key at all?** buckclips still runs. Clips are ranked by signals only, and the run notes say so.

### Cost control

Every run has an LLM budget, `cost.max_usd_per_run` (default **$1.00**; `0` disables it). It works like this:

- **Before LLM review**, the CLI shows a worst-case estimate. It asks for confirmation when the estimate is above `cost.confirm_above_usd` (default $0.50) and it's running in a terminal. `--yes` skips the question; without a terminal (CI, scripts) it never waits, so automation is never blocked.
- **`--max-cost USD`** overrides the cap for one run (`0` removes it). `BUCKCLIPS_COST__MAX_USD_PER_RUN` does the same from the environment.
- **Before each call**, its worst case is checked against what's left of the budget. If the budget runs out, the run finishes **gracefully with partial results**: unreviewed clips keep their signal ranking, and the reason is shown.
- **Every call is logged** to `<project>/llm_calls.jsonl` (no content), and totals go to `<project>/run_summary.json`.

Prices come from the `[pricing]` table in config, falling back to LiteLLM's built-in price list. A model with no known price is budgeted at a conservative fallback rate (`cost.unpriced_*_per_mtok`), and the CLI warns you.

Typical spend with the defaults is a few US cents per hour of VOD. Most of it is the comparative rerank and the vision review of about 1.5× the number of shorts you asked for.

### API keys

Paste a key in the web app's **Settings → API keys** (saved in the system keychain, never a file) for Anthropic, Google Gemini, OpenAI, OpenRouter, Groq, xAI (Grok), DeepSeek or Mistral; Anthropic and Gemini can also switch every role at once. Keys are also read from the environment, or from `.env` in the current directory (git-ignored; copy `.env.example`); those win over saved keys. They are never part of the settings, so `buckclips config show` can't print them. Provider errors sometimes quote a key back; buckclips redacts key values and key-shaped strings from every artifact, `llm_calls.jsonl`, log record and error message before it's written or shown (ADR 0020).

### Adding a provider

There's nothing to add in buckclips: install nothing, set the provider's key, and point a role at its LiteLLM model string. If the provider isn't in LiteLLM's price list, add a `[pricing."<model>"]` entry so the budget is accurate.

## Transcription backends

| Backend | Best for | Install | Model setting (default) |
|---|---|---|---|
| `mlx` (mlx-whisper) | Apple Silicon Macs | included (installed automatically on Apple Silicon) | `transcribe.mlx_model` (`mlx-community/whisper-large-v3-turbo`) |
| `faster-whisper` | NVIDIA GPUs and CPU | `uv sync --extra cuda` / `--extra cpu` | `transcribe.faster_whisper_model` (`large-v3-turbo`) |
| `api` | No local compute | included | `transcribe.api_model` (`groq/whisper-large-v3-turbo`, needs `GROQ_API_KEY`) |

`transcribe.backend = "auto"` (the default) picks `mlx` on Apple Silicon when installed, then `faster-whisper`, then `api`.

**Speed and size.** The first run downloads the model, about 1.6 GB for large-v3-turbo. To trade accuracy for speed, set the model to a smaller one, e.g. `mlx-community/whisper-small-mlx`, or `small` for faster-whisper.

### Adding a transcription backend

Implement the protocol and register an entry point:

```python
import numpy as np

from buckclips.config import TranscribeSettings
from buckclips.models import Segment, Word
from buckclips.transcribe import ChunkResult


class MyBackend:
    name = "mine"

    def __init__(self, settings: TranscribeSettings) -> None:
        self.model = "my-model-v1"

    def transcribe(self, audio: np.ndarray, language: str | None) -> ChunkResult:
        # audio: float32, 16 kHz mono, one chunk. Return chunk-relative times.
        return ChunkResult(
            language="en", segments=[Segment(start=0, end=1, text=" hi", words=[...])]
        )
```

```toml
[project.entry-points."buckclips.transcribers"]
mine = "my_package:MyBackend"
```

Then set `transcribe.backend = "mine"`. Word timings are required: captions and boundary snapping depend on them.
