# `buckclips.transcribe`

**Job:** turn `media/audio.wav` into `transcript.json`: speech segments with **word-level timings** on the source timeline, from any backend.

## Public interface

| Name | What it does |
|---|---|
| `TRANSCRIBE` | The pipeline stage. |
| `TranscriptionBackend` (protocol) | `name`, `model` and `transcribe(audio: float32 ndarray, language) -> ChunkResult`. Times are relative to the chunk. |
| `create_backend(settings.transcribe)` | Builds the configured backend; `"auto"` picks the best one for the machine. Raises `BackendUnavailableError` with an install hint. |
| `auto_backend_name()` | `mlx` on Apple Silicon (if installed), else `faster-whisper`, else `api`. |

## Backends

| Name | Engine | Notes |
|---|---|---|
| `mlx` | mlx-whisper (Metal) | Default on Apple Silicon. `hallucination_silence_threshold` skips phantom words in silence. |
| `faster-whisper` | CTranslate2 | NVIDIA or CPU. Silero VAD enabled. |
| `api` | LiteLLM `transcription()` | Groq, OpenAI and other hosted Whisper. Chunks stay under upload limits. |
| *plugin* | entry point `buckclips.transcribers` | Any class taking `TranscribeSettings`. |

## How a long VOD is processed

1. **Chunking** (`audio.plan_chunks`). The WAV is memory-mapped and split into roughly `chunk_minutes` pieces. Each boundary moves to the quietest 0.25 s window within ±20 s (capped at a quarter of a chunk), so cuts rarely fall mid-word.
2. **Per-chunk checkpoints** in `transcribe/chunks/NNNN.json`, keyed by backend, model, language, chunk bounds and the audio file identity. If you interrupt a 6-hour transcription and run again, it resumes from the next unfinished chunk.
3. **Language pinning.** The language detected in the first chunk with speech is forced on later chunks, because per-chunk detection flips during music-only or loud gameplay.
4. **Cleanup** (`postprocess.py`):
   - Drops Whisper's own "this was silence" segments (`no_speech_prob > 0.6` and `avg_logprob < -1`).
   - Drops repetitive loops (`compression_ratio > 2.6`, or more than two identical consecutive segments).
   - Drops short, unsure phantom phrases ("thanks for watching").
   - Repairs zero-length or out-of-order word timings instead of dropping the words.

`condition_on_previous_text=False` everywhere: conditioning makes Whisper loop on hallucinations through long game-audio-only stretches.
