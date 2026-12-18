# Highlight detection

Transcript-only clippers miss most gaming highlights. A clutch play, a jump scare or chat erupting in `KEKW` often comes with few words. buckclips scores **every half-second of the stream** from several independent signals. It proposes clips from that score and only then (optionally) asks an LLM to rank them. Every clip records *why* it was chosen.

```mermaid
flowchart LR
  S[signals/*.json<br/>raw series] --> N[normalise per stream<br/>robust z-score]
  N --> L[shift chat by<br/>estimated lag]
  L --> F[weighted fusion<br/>+ agreement bonus<br/>− static penalty]
  F --> SM[smooth σ=2s]
  SM --> SH[short candidates<br/>peaks → build-up → reaction → snap]
  SM --> LO[long candidates<br/>episodes between menus/game changes]
  SH & LO --> C[candidates.json<br/>+ why records]
  C --> R[LLM rerank + vision review<br/>optional]
```

## 1. Signals

Each signal is a raw series with one value per 0.5 s. See [`core/buckclips/signals/README.md`](https://github.com/noobiekode/buckclips/blob/main/core/buckclips/signals/README.md) for the list: loudness, onsets, voice excitement, motion, cuts, static penalty, transcript cues, chat velocity, chat hype and the YouTube heatmap.

## 2. Normalising against the stream itself

A quiet streamer's shout and a loud streamer's shout have very different dB values. So each signal is compared with **its own recent history**:

```
z(t) = (x(t) − rolling_median(x, 10 min)) / (1.4826 × rolling_MAD(x, 10 min))
s(t) = clip(z(t), 0, 6) / 6
```

- **Median and MAD**, not mean and standard deviation, so the highlights themselves don't inflate the baseline. The factor 1.4826 makes MAD comparable to a standard deviation.
- **Rolling over 10 minutes**, so a quiet lobby and a loud match are each judged against themselves.
- **Gated signals use their active bins only.** `audio.voice` only means something while someone is talking, so it records its speech ranges (`active`). The baseline is computed from speech bins alone, and silence scores as neutral. Before this, the filler value outside speech became the rolling median whenever the streamer talked less. Any speech then looked like yelling: on a live Hindi stream, p95 z went from 0.9 to 4.7 when speech coverage fell from 65 % to 48 %, and 12 of 15 picks landed in the last 40 minutes.
- **Clipped at 0:** only above-normal moments count.
- **Capped at 6:** one absurd outlier, such as a mic peak, can't dominate.
- **Sparse signals** (a small chat with zero messages most of the time) get a scale floor based on the global spread. A single message can therefore never look like an explosion.

## 3. Chat lag

Chat reacts **after** the moment, because of broadcast delay plus reading and typing time. buckclips estimates the lag per VOD:

1. Take the *rises* (onsets) of chat activity and of the other signals.
2. Cross-correlate them over 2–15 s.
3. Take the best lag. If the correlation is weak, fall back to 6 s.

The chat series are then shifted earlier by that lag. We correlate rises, not levels, because a 2 s explosion and a 10 s chat flood only line up unambiguously at their starts.

The lag used is printed in the run notes and recorded in every clip's `why`.

## 4. Fusion

```
excite(t) = Σ wᵢ·sᵢ(t) / Σ wᵢ                 (over signals available for this VOD)
agree(t)  = 1 + β·(count − 1)  if count ≥ 2     (count = signals with s > 0.5; β = 0.15)
H(t)      = smooth( excite · agree · (1 − w_static · static) ,  σ = 2 s )
```

- **Missing signals don't hurt.** The weights renormalise over what exists, so a VOD without chat is scored from audio, video and transcript alone.
- **Agreement matters.** Real highlights move several independent signals at once; a loud ad or a barking dog moves one.
- **Static screens are penalised:** menus, loading, BRB and AFK.

## 5. Candidates

**Short clips (15–90 s, for 9:16):**

1. **Peaks.** The highest points of `H`, at least 45 s apart, taking 3× as many as wanted (the LLM chooses among them later).
2. **Build-up.** From the peak, walk *back* while the score stays above 30% of the peak, for at most 25 s, and at least 3 s. Gaming clips need the setup.
3. **Reaction.** Walk *forward* the same way, for at most 20 s and at least 4 s.
4. **Length.** Too short: grow around the peak, 60% before and 40% after. Too long: keep the 90 s window with the most score around the peak.
5. **Snapping.** Each boundary moves up to 3 s to the best edit point, in this order: a scene cut, then a pause of 0.3 s or more between words, then a sentence edge. It never lands inside a word.
6. **De-duplication.** A clip overlapping a better one by more than 25% is dropped.

**Long cuts (5–10 min, for 16:9):**

1. **Hard boundaries:**
   - chapter changes (on Twitch these are game switches);
   - static stretches longer than 15 s (menus, lobbies, loading screens, BRB).
2. **Episodes.** The spans between boundaries. One that is too long is split at its quietest moment (score smoothed over 30 s) until it fits.
3. **Scoring:** `intensity × (0.6 + 0.2·arc + 0.2·coverage)`.
   - **intensity:** the mean of the top 20% of the score;
   - **arc:** 1 if the peak falls in the second half (rising action with a payoff), else 0.5;
   - **coverage:** the share of time with above-median activity.

## 6. LLM ranking and vision review (optional)

With an API key, the `detect.rank` stage refines the signal ranking. Without one, or when the cost cap is reached, the signal ranking is used as is.

1. **Batch scoring** with the `bulk` (cheap) model:
   - Every short candidate is shown as a card: timing, top signal evidence (e.g. `chat.velocity 14 chatters/5s (+5.2σ)`), reactions, and the transcript lines around it with ids `L1`, `L2`, ….
   - The model scores 0–100 on the full range, picks a category (clutch, fail, funny, rage, wholesome, skill, story, reaction, other), and may set `keep=false`.
   - Batches have near-equal sizes, so a lone tail candidate isn't judged without peers.
2. **Comparative rerank** with the `rank` (strong) model, over the best 2× of the number wanted:
   - Scores from separate batches aren't comparable, so the model re-scores them against each other.
   - It may move a boundary, but **only to a transcript line id it was shown**. Code converts the id to a time and rejects moves that would drop the peak or break the length limits.
   - It writes an on-screen **hook** in the stream's language.
3. **Vision review** with the `vision` model, for the top 1.5×:
   - The model sees an 8-frame contact sheet and answers closed questions: scene type, "is something notable happening", and the tile where the action starts.
   - Menus, lobbies, loading screens and BRB are **rejected**.
   - A dead lead-in can be trimmed.
4. **Final score:** `(0.45·signal + 0.40·LLM + 0.15·vision) / weights used`, configurable in `[detect.rank.weights]`. A clip the LLM never reviewed, for example because the budget ran out, gets a neutral LLM prior of 0.5, so skipping review can't make it outrank reviewed clips.

The LLM never invents timestamps. It chooses among candidates, line ids, enums and tile numbers that code gave it. Transcript and chat text are passed as untrusted data.

## 6b. Finding a moment you describe

Tell buckclips what you're looking for, and clips that show it come first: in the Create page's **Looking for a moment?** box, with `buckclips run <url> --find "when I clutch the 1v4"`, or as `detect.find` in `buckclips.toml`.

- **In the words.** buckclips looks for the description's words in the transcript, with rare words ("Byron", "1v4") counting for more than common ones. Wherever they are said, it makes a clip around that spot, even if nothing peaked there. This needs no AI key.
- **With AI.** When a model is set up, it also reads the transcript and points out where the moment happens, and it rates every candidate on how well it shows it. This catches moments described in other words ("the boss fight" for "he finally beat the dragon"), and gaming moments the signals and chat give away.
- **Ranking.** For shorts, a clip's match counts for 60 % of its score. Clips of the moment come first, and the best of the rest fill the remaining places. Each clip shows its match under "Why this clip".

Changing the description re-runs only detection and ranking. Download, transcription and signals stay cached, so trying another description on the same video is quick. Design: [ADR 0038](decisions/0038-find-a-moment.md).

## 7. "Why" records

Every candidate carries a `why` record (in `candidates.json`, later in each clip's `why.json`) with:

- the peak time and fused score;
- the **agreeing signals**;
- per signal: raw value with unit, robust z, strength, weight and **share of the score**;
- the static penalty and chat lag;
- boundary decisions, e.g. `start snapped -1.8s to scene cut`;
- categories (funny / hype / shock / fail) from chat and transcript events inside the clip;
- `llm`: batch score, category, rank score, hook and reasons;
- `vision`: scene, notable, action tile;
- `find`: when you described a moment, how well the clip shows it (0..1), whether words or the AI found it, and the words it was found in.

## 8. Tuning

**Look first.** Every run writes `<project>/timeline.html`. It shows every signal's strength, the fused score and the chosen clips; open it in a browser.

**Presets** set all weights at once, in `buckclips.toml`:

```toml
[detect]
preset = "fps"   # default, fps, moba, horror, chatting
```

| Preset | Emphasises |
|---|---|
| `default` | Balanced |
| `fps` | Audio onsets (gunfire) and cuts (kill-cams); less raw motion |
| `moba` | Chat and motion during team fights; ignores cuts |
| `horror` | Sudden audio and screams; motion barely matters |
| `chatting` | What's said and how chat reacts |

**Single weights** go on top of the preset:

```toml
[detect.weights]
"chat.velocity" = 2.0   # my chat is huge and reliable
"video.motion" = 0       # 0 disables a signal in scoring
```

**Shape of clips:**

```toml
[detect.short]
count = 8           # or "auto"
max_s = 60          # TikTok-friendly
pre_roll_max_s = 15 # less build-up
```

All settings are listed in [configuration.md](configuration.md#detect).

**Adding a preset.** Drop a `<name>.toml` with a `[weights]` table into `core/buckclips/detect/presets/` and send a PR. A preset tuned for one game genre is a great first contribution.
