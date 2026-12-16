# `buckclips.signals`

**Job:** compute one raw time series per highlight cue, sampled every `signals.hop_s` seconds (default 0.5 s). Signals only *measure*. Normalising, weighting and picking moments happen in `buckclips.detect`, so every series here stays interpretable ("-12 dBFS", "14 chatters per 5 s").

## Public interface

| Name | What it does |
|---|---|
| `SIGNALS` | The pipeline stage. Writes `signals/<name>.json` (`SignalSeries`) and `signals/index.json` (`SignalIndex`). |
| `Signal` (protocol) | `names: tuple[str, ...]` and `compute(inputs) -> list[SignalSeries]`. One computation may emit several series. |
| `SignalInputs` | Lazy access to `source`, `media`, `transcript` and `chat`, plus `hop_s`, `n_bins` and `bin_of(t)`. |
| `series(name, values, hop_s, ...)` / `unavailable(name, hop_s, note)` | Helpers for building results. |

## Built-in signals

| Name | Source | Measures | Notes |
|---|---|---|---|
| `audio.loudness` | `audio.wav` | RMS level per bin (dBFS) | Relative spikes matter, not absolute level |
| `audio.onset` | `audio.wav` | Spectral flux: summed increases in log-magnitude between 64 ms frames (max per bin) | Gunshots, explosions, desk slams. Steady music stays low |
| `audio.voice` | `audio.wav` + transcript | 300–3000 Hz band energy **only while speech is present** | Shouting and screaming. Without the speech gate, game music would count |
| `video.motion` | proxy | Mean absolute frame difference (grey levels) at 4 fps, 160 px wide | Action vs menus and talking |
| `video.cuts` | proxy | Hard cuts per 5 s (events list each cut) | A cut needs both a whole-picture histogram change and a motion spike, so fast pans don't count |
| `video.static` | proxy | 1 when a 10 s rolling mean of motion is below 1 grey level, or the frame is near-black | **Penalty**: menus, loading, BRB, AFK |
| `transcript.cues` | transcript | Lexicon hits (hype, shock, fail, funny, profanity), `!`, and speech rate above 1.5× the streamer's median | Lexicons are editable TOML per language |
| `chat.velocity` | chat | **Distinct** chatters in a sliding 5 s window | Exact count, so one spammer never looks like a crowd |
| `chat.hype` | chat | Messages containing a reaction token or emote in 5 s; events per category | `lexicons/chat.toml`; one hit per message |
| `external.heatmap` | `source.json` | YouTube "most replayed", interpolated | Often missing on streams |

A signal that can't be computed (no chat, no speech, audio-only source) is written with `available: false` and a `note`. It is never an error. If a signal *crashes*, the stage records a warning, marks it unavailable and continues.

## Lexicons

- `lexicons/<lang>.toml`: transcript phrases per category, each with a `weight`. Matching is case-insensitive and on word boundaries (Indic letters count as word characters; nukta and chandrabindu are folded). Add a file for a new language (ADR 0012). For any non-English transcript, `en.toml` is applied too, because streamers code-switch.
- `lexicons/hi.toml`: Hindi/Hinglish in Devanagari, including Devanagari spellings of English hype words (Whisper writes "let's go" as "लेट्स गो" in Hindi mode). **Proposed, to be tuned on real streams.**
- `lexicons/chat.toml`: emote and reaction tokens per category (`funny`, `hype`, `shock`, `fail`), including romanized Hinglish chat words (`op`, `zabardast`, `bawal`, …).

## Performance

Audio is processed in 60 s blocks from the memory-mapped WAV. One hour of audio takes about 1 s on an M1 Pro, with a peak of about 0.4 GB. Video needs one ffmpeg decode of the proxy at 4 fps.
