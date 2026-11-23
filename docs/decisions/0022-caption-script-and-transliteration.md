# 0022. Caption Hindi streams in romanized Hinglish by default, transliterated by the cheap model

- Status: accepted (implemented in A8, 2026-11-23; `captions.display` in the plan holds the result)
- Date: 2026-11-19
- Related: 0012, 0021

## Context

Hindi and Hinglish streams are transcribed in Devanagari (ADR 0021). Whisper in English mode translates instead of transcribing. Most of the audience of Indian gaming creators reads romanized Hinglish ("bhai ye kya ho gaya") on Shorts and Reels, not Devanagari. In Hindi mode, Whisper also writes the English words a streamer uses in Devanagari ("सब्सक्राइब", "लेट्स गो"). A mechanical romanization would give "sabsakraib" and "lets go", where people expect "subscribe" and "let's go".

Captions are word-level karaoke (A8). Each word's highlight follows its own start and end time, so any rewrite must keep a one-to-one mapping to the timed words.

## Decision

- **Setting:** `captions.script = "roman" | "native"`. It defaults to `roman` for transcripts in Indic scripts (Hindi first; the same path serves Marathi, Bengali, Tamil, …). `native` keeps the transcript's own script. Latin-script languages ignore it.
- **Transliterate with the `package` role (cheap model), only for selected clips.** Rendered clips are a few minutes in total, never the whole stream. The cost goes through the normal cost meter and cap.
- **Word-for-word, by index.** The model receives the clip's words as a numbered list and returns one romanized string per index (a Pydantic schema with exactly N items). It never sees or returns timestamps (AGENTS.md rule 4). Each output replaces the text of the word with the same index, so every karaoke timing is untouched. A word may legitimately map to an empty string (fillers) or keep punctuation. A count mismatch is a validation error and goes through the repair loop.
- **English words come back as English.** The prompt asks for common Hinglish spelling for Hindi words ("kya", "bhai", "nahi") and standard English spelling for English words spelled in Devanagari ("सब्सक्राइब" → "subscribe", "लेट्स गो" → "let's go").
- **Fallback:** without an LLM key, or when the budget is spent, use a deterministic rule-based romanization (no dependency beyond a small table), and the run notes say captions are lower quality. If even that is unavailable, fall back to `native`. Captions never block a render.
- **Cache:** the transliteration is stored per clip in the edit plan, so re-renders and style changes don't call the model again.

## Alternatives considered

- **Whisper English mode:** this is translation, which changes what the streamer said.
- **Rule-based transliteration only (e.g. ITRANS-style):** cheap and offline, but it produces "sabsakraib" for English loanwords and unnatural spellings ("kyaa", "naheen"). It is kept as the fallback.
- **Transliterating the whole transcript:** better consistency, but it costs on the order of the full stream's tokens per run, for text nobody sees.
- **Asking the model to re-segment or retime words:** this breaks karaoke sync and violates the rule that LLMs never produce timestamps.

## Consequences

- The edit plan gains a per-word display-text field. The transcript itself stays in its original script, so detection and lexicons are unaffected.
- Spelling of Hinglish isn't standardised, so the prompt fixes a house style. Creators can switch to `native`, or fix individual words in the editor (C1).
- One additional cheap-model call per clip, budgeted like the other `package` calls.
- The web UI (B2) shows the script choice per project.
