# Highlight detection

> Written alongside milestones A4–A6. The full design is in [ANALYSIS.md §4](ANALYSIS.md#4-gameplay-highlight-scorer-detailed-design).

In short, the pipeline works like this:

1. Every signal becomes a time series at 2 Hz.
2. Each series is normalised against **its own stream's baseline**, using a robust z-score.
3. The series are fused with configurable weights, with a bonus when independent signals agree.
4. Peaks and segments become candidate clips.
5. An LLM reranks the candidates, and a vision model reviews frames from the best ones.
6. Every clip gets a `why` record explaining its score.

## Signals (implemented)

Every signal is a raw series with one value per 0.5 s. The built-in set is documented in [`core/buckclips/signals/README.md`](../core/buckclips/signals/README.md):

- audio: loudness, onsets, voice excitement;
- video: motion, cuts, and a static-screen penalty;
- transcript cues;
- chat: distinct chatters and reaction hype;
- YouTube heatmap.

To inspect them for a project, open `<project>/signals/<name>.json`. A plotted timeline arrives with the scorer.
