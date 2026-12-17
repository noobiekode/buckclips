# 0038. Find a moment: clips of what the user describes

- Status: accepted
- Date: 2026-12-17
- Related: 0009 (cost cap), 0011 (LLM ranking), 0037 (speaker tracking)

## Context

Detection finds the *strongest* moments. Often the user already knows what they want: "when I clutch the 1v4", "the boss fight", "when he talks about Lord Byron". Without a way to say so, they have to scroll through the timeline and trim a clip by hand. Paid clippers rank by their own idea of virality. They don't take a description.

A described moment is often quiet. On a podcast, a story doesn't peak in loudness or chat, so it may not even be among the candidates.

## Decision

- **One setting, `detect.find`** (at most 300 characters; empty = off). It can be set from `buckclips run --find`, the `find` field of `POST /runs`, Autopilot watch options, the MCP tool `make_clips` and the Create page's "Looking for a moment?" box.
- **Word matching, always and free** (`detect/find.py`). The description's words, without stop words and lightly stemmed, are looked for in windows of transcript lines up to 25 s long. Each word is weighted by how rare it is in this transcript, so "Byron" counts for more than "love". A window holding at least half of the weight is a match, and the whole description said word for word scores 1. `detect.candidates` makes a short clip around each match that no candidate already shows (ids `f01`…), starting 4 s before it and snapped like any other candidate. A candidate that already shows a match is tagged with it instead.
- **AI search, when a model is set up** (`detect.rank`). The bulk model reads the transcript in chunks of numbered lines and answers with line ids and a relevance score. It never answers with times, so it can't invent them. Places with relevance of 50 or more become clips the same way (ids `a01`…).
- **Ranking by match.** Every candidate has a 0..1 match: the scoring model's own `match` when it gave one, otherwise the AI search's relevance or the word match. For shorts the final score is `0.6 × match + 0.4 × usual score`, so clips of the moment come first and the rest fill the remaining places. The rerank prompt says a clip that shows the moment beats a stronger one that doesn't.
- The app shows the match under "Why this clip" and a "✓ match" chip on the card. The API returns it as `why.match`.

## Consequences

- With an AI key, a run with `find` makes one more bulk call per ~12,000 characters of transcript (about every 15 minutes of talk). The cost estimate counts these calls, and the run's spend cap covers them.
- Without a key, finding a moment relies on its words being said. Wordless gaming moments still rank by signals. The AI's match (it reads the signals and the transcript of each candidate) is what finds them.
- Long cuts aren't steered by `find`.
- Changing `find` re-runs detection and ranking only: download, transcription and signals stay cached.
