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

| Backend | Best for | Install | Model setting (default) |
|---|---|---|---|
| `mlx` (mlx-whisper) | Apple Silicon Macs | `uv sync --extra mac` | `transcribe.mlx_model` (`mlx-community/whisper-large-v3-turbo`) |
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
