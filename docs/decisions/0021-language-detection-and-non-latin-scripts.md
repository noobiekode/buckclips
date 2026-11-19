# 0021. Detect the language from sampled probabilities, and make repetition checks script-aware

- Status: accepted (2026-11-19, with the language rule generalised)
- Date: 2026-11-19
- Amends: 0012

## Context

A live run on a 2.5-hour Hindi/Hinglish GTA VI stream (GamerFleet) went wrong in three ways:

1. **Wrong language.** The language was detected from the first 30 s of the first chunk (an intro with music and a few English words) and pinned. Whisper then *translated* the whole stream into invented English ("10 million subscribers will be married").
2. **Voting doesn't fix it.** Majority voting over 7 windows still chose English, 7–0. Whisper under-detects Hinglish (clearly Hindi speech scored `en=0.74, hi=0.19`), and English game dialogue dominates gameplay windows (`en=0.99`). A genuinely English streamer, by contrast, scores about 0.00 for other languages.
3. **Byte-based repetition checks break non-Latin scripts.** Whisper's `compression_ratio_threshold` (2.4) is measured on UTF-8 bytes. Ordinary Devanagari, at 3 bytes per character, measured 2.45–3.6, so every window was re-decoded at higher temperatures. That was 3–6× slower and produced *worse* text. Our filter (`> 2.6`) also dropped real Hindi speech as "loops".

A fourth issue isn't about language: over game audio, Whisper loops ("दो दो दो …" up to the token limit), and on a busy gameplay stretch transcription fell to 1.2× realtime.

## Decision

- **Language:** read Whisper's language probabilities (one encoder pass, no decoding) from 15 windows spread over the stream, skipping the first and last 5 %. **English only wins when no other language is clearly present.** Any non-English language that reaches `transcribe.language_min_prob` (default 0.15) in at least `transcribe.language_min_windows` of the windows (default a quarter, and at least two) is preferred over English; among several, the highest total wins. Otherwise the highest total wins. The rule isn't specific to Hindi: English game dialogue, trailers and intros shouldn't beat any streamer's own language. Forcing the non-English language on code-switched speech only spells the English words in its script, while forcing English translates.
- **Override and visibility:** `--language` / `transcribe.language` skips detection. The evidence is written to `transcribe/language.json`, and the CLI says which language was detected and how to override it. The web UI (B2) will show the detected language with a selector, and a change re-transcribes while reusing the downloaded media.
- **Repetition:** scale Whisper's threshold ×1.7 for Indic/CJK/Thai-family languages and ×1.4 for Cyrillic/Greek/Arabic/Hebrew. Our own loop filter uses a script-neutral ratio, with each distinct character mapped to one byte. On real text this scores normal Hindi 1.3–1.7, English 1.4, and loops 3.3–11.
- **VAD:** silence non-speech audio before mlx-whisper with Silero VAD (`transcribe.vad`, default on). `silero-vad` (MIT) is a core dependency on Apple Silicon only, where its torch dependency already comes with mlx-whisper; elsewhere it's used if installed. faster-whisper has its own. On the busy gameplay stretch, VAD plus the script-aware threshold took transcription from 1.2× to 2.0× realtime. It's not more because in-game dialogue counts as speech (537 of 600 s).
- **Lexicons:** add `hi.toml` with Devanagari phrases, including Devanagari spellings of English hype words, and apply `en.toml` as well to every non-English transcript.

## Alternatives considered

- **Always force English for Indian creators:** this produces translation, not transcription.
- **Per-chunk detection without pinning:** flips with game audio, and each chunk's language would differ.
- **Disabling Whisper's temperature fallback entirely:** fast, but loses the retry that genuinely rescues looping English windows.
- **Romanized Hinglish output (Whisper in English mode):** this is translation. Romanized captions need a transliteration step; that's a captions decision (A8), not a transcription one.

## Consequences

- Hinglish streams are transcribed in Devanagari. Captions for audiences who read romanized Hinglish need transliteration later (A8).
- English game dialogue is still transcribed (VAD can't tell it from the streamer) and appears in Devanagari transliteration when the stream is Hindi. It's mostly removed by the loop filter, but some remains.
- Indian streamers who speak English with an accent stay English unless Hindi crosses the threshold in a quarter of the windows. `--language en` fixes any misfire.
- Whisper also confuses Hindi with Urdu. The larger total wins, and a misfire is fixed with `--language hi`.
