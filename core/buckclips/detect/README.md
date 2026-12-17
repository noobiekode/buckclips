# `buckclips.detect`

**Job:** turn signal series into ranked clip candidates, each with a machine-readable explanation. The user-facing design and tuning guide is [docs/highlight-detection.md](../../../docs/highlight-detection.md).

## Public interface

| Name | What it does |
|---|---|
| `DETECT_CANDIDATES` | The stage. Writes `candidates.json` (`Candidates`), `timeline.json` (`Timeline`) and `timeline.html`. |
| `fuse(series, cfg, n_bins, hop_s) -> Fusion` | Normalisation, chat lag, weighting, agreement bonus, static penalty, smoothing. |
| `robust_z(x, window_bins)` | Rolling median/MAD z-score with a sparse-signal floor. |
| `short_candidates(...)` / `long_candidates(...)` | Peak-based shorts and episode-based long cuts. |
| `pick_peaks(h, min_gap, limit)` | Greedy non-maximum suppression. |
| `breakdown(why) -> dict[str, int]` | 0-100 sub-scores (energy, chat, crowd, talk, ai) read from a `WhyRecord`; parts with no available signal are left out. |

## Files

| File | Contents |
|---|---|
| `fusion.py` | All scoring maths, documented step by step in the module docstring |
| `candidates.py` | Short and long candidate construction, de-duplication, automatic counts |
| `breakdown.py` | Sub-scores behind a clip's score, for the app, the API and MCP |
| `snap.py` | Boundary snapping to cuts, pauses and sentences; never inside a word |
| `timeline_html.py` | Self-contained HTML plot (no network), used for tuning |
| `presets/*.toml` | Weight presets per genre |

## Invariants

- Candidates always lie within `[0, duration]`, satisfy `start < end`, and short ones respect `min_s`/`max_s` (up to snapping tolerance).
- A signal missing for this VOD never lowers scores, because weights renormalise.
- Every candidate's `why.contributions` shares sum to 1 (when any signal is present).
