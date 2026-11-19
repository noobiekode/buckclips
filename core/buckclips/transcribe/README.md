# `buckclips.transcribe`

**Job:** turn `media/audio.wav` into `transcript.json`: speech segments with **word-level timings** on the source timeline, from any backend.

## Public interface

| Name | What it does |
|---|---|
| `TRANSCRIBE` | The pipeline stage. |
| `TranscriptionBackend` (protocol) | `name`, `model` and `transcribe(audio: float32 ndarray, language) -> ChunkResult`. Times are relative to the chunk. Optional `language_probs(audio) -> dict[str, float]` makes language detection cheaper and better. |
| `create_backend(settings.transcribe)` | Builds the configured backend; `"auto"` picks the best one for the machine. Raises `BackendUnavailableError` with an install hint. |
| `auto_backend_name()` | `mlx` on Apple Silicon (if installed), else `faster-whisper`, else `api`. |

## Backends

| Name | Engine | Notes |
|---|---|---|
| `mlx` | mlx-whisper (Metal) | Default on Apple Silicon. `hallucination_silence_threshold` skips phantom words in silence. Silero VAD runs first when `silero-vad` is installed (`vad.py`). |
| `faster-whisper` | CTranslate2 | NVIDIA or CPU. Silero VAD enabled. |
| `api` | LiteLLM `transcription()` | Groq, OpenAI and other hosted Whisper. Chunks stay under upload limits. |
| *plugin* | entry point `buckclips.transcribers` | Any class taking `TranscribeSettings`. |

## How a long VOD is processed

1. **Chunking** (`audio.plan_chunks`). The WAV is memory-mapped and split into roughly `chunk_minutes` pieces. Each boundary moves to the quietest 0.25 s window within ±20 s (capped at a quarter of a chunk), so cuts rarely fall mid-word.
2. **Per-chunk checkpoints** in `transcribe/chunks/NNNN.json`, keyed by backend, model, language, chunk bounds and the audio file identity. If you interrupt a 6-hour transcription and run again, it resumes from the next unfinished chunk.
3. **Language detection and pinning** (ADR 0021). For sources of 5 minutes or more, Whisper's language probabilities are read from 15 windows spread over the stream (skipping the first and last 5 %). English only wins when no other language is clearly present: any other language reaching `language_min_prob` (0.15) in at least `language_min_windows` (a quarter) of the windows is preferred, because Whisper under-detects code-switched speech such as Hinglish, and English game dialogue swamps gameplay windows. Otherwise the highest total wins. The result (with each window's top three) is written to `transcribe/language.json` and pinned for every chunk. `--language` / `transcribe.language` skips detection.
4. **Voice activity detection** (mlx, when `silero-vad` is installed): non-speech audio in each chunk is replaced with silence before Whisper, so game audio and music aren't decoded. Timestamps are unchanged. faster-whisper runs its own Silero VAD.
5. **Cleanup** (`postprocess.py`):
   - Drops Whisper's own "this was silence" segments (`no_speech_prob > 0.6` and `avg_logprob < -1`).
   - Drops repetitive loops: a script-neutral compression ratio above 2.6 (each character counts once, so Devanagari isn't penalised for its 3-byte UTF-8), or more than two identical consecutive segments.
   - Drops short, unsure phantom phrases ("thanks for watching").
   - Repairs zero-length or out-of-order word timings instead of dropping the words.

`condition_on_previous_text=False` everywhere: conditioning makes Whisper loop on hallucinations through long game-audio-only stretches. Whisper's own `compression_ratio_threshold` (2.4, measured on UTF-8 bytes) is scaled ×1.7 for Indic/CJK languages and ×1.4 for Cyrillic/Arabic/Greek/Hebrew; otherwise ordinary Hindi trips it and every window is re-decoded at higher temperatures (3–6× slower, worse text).
