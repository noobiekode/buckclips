# 0012. Transcribe and caption in the source language; make cue lexicons per language

- Status: accepted
- Date: 2026-11-19
- Answers: Open Question Q8

## Context

Whisper-family models handle about 100 languages and detect the language automatically. Gaming streams are global.

Some parts of the system are language-specific:

- the transcript-cue lexicon (hype words and profanity);
- prompts;
- caption fonts (glyph coverage).

## Decision

- **Transcription:**
  - Language is auto-detected by default; it can be forced with `transcribe.language`.
  - Captions use the transcript's language.
  - No translation in v0.1.
- **Lexicons:** `config/lexicons/<lang>.toml`, with **English shipped in v0.1**. Other languages fall back to language-neutral cues (laughter tokens, `!`, speech-rate spikes) and the chat emote lexicon, which is mostly language-neutral. Contributors add languages by adding a file.
- **LLM:** prompts are in English, and the model is told to write titles, captions and hashtags in `package.language`. The default `auto` means "the transcript language".
- **Caption fonts:** the default caption font must cover Latin, Cyrillic and Greek. For other scripts, the glyph-coverage check (Phase A8) falls back to a configurable font, such as Noto Sans CJK, when one is installed.

## Alternatives considered

- **English-only v0.1.** Cheaper, but it fails our non-English users, and multilingual support costs little at this stage.

## Consequences

- Tests include at least one non-English transcript fixture.
