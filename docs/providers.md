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

You can also set them in `.env` with `BUCKCLIPS_MODELS__RANK=...`. Any [LiteLLM model string](https://docs.litellm.ai/docs/providers) works: OpenAI, Gemini, Groq, OpenRouter, or a local Ollama model (`ollama_chat/<model>`). Mixing providers is fine, for example a local model for `bulk` and Claude for `rank`.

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

Keys are read from the environment, or from `.env` in the current directory (git-ignored; copy `.env.example`). They are never part of the settings, so `buckclips config show` can't print them. Provider errors sometimes quote a key back; buckclips redacts key values and key-shaped strings from every artifact, `llm_calls.jsonl`, log record and error message before it's written or shown (ADR 0020).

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
