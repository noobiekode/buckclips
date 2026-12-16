# 0009. Estimate LLM cost up front, enforce a per-run cap and log actual spend

- Status: accepted
- Date: 2026-11-19
- Answers: Open Question Q4

## Context

Users bring their own API keys. A multi-hour VOD can generate many LLM calls, and a surprise bill destroys trust. The product owner asked for:

- a configurable cap that is on by default;
- a cost estimate before the run;
- a graceful stop with partial results;
- the actual cost logged per run.

## Decision

- **Pricing source:**
  1. The `[pricing]` table in config (USD per million input/output tokens, keyed by model string).
  2. LiteLLM's cost map as a fallback.
  3. If both are unknown, the model is treated as **unpriced**. A warning is shown, and the cap uses a conservative configurable fallback price.
- **Estimate:** before any LLM stage, `detect` and `package` compute the planned calls (windows, candidates, frames) and their approximate tokens. The CLI shows the estimate and asks for confirmation when it exceeds `cost.confirm_above_usd`; `--yes` skips the prompt.
- **Cap** (`cost.max_usd_per_run`, default **$1.00**, `0` disables it):
  - A shared `CostMeter` is checked **before** each call, against the estimated cost of that call.
  - If the call would exceed the cap, the meter raises `BudgetExceeded`.
- **Graceful degradation:** stages catch `BudgetExceeded` and fall back to results that need no LLM:
  - detection keeps the signal-only ranking for candidates that were not reviewed;
  - packaging uses template titles.

  The run is marked `partial`, and the reason is recorded.
- **Logging:** every call's tokens and cost are appended to `llm_calls.jsonl` in the workspace. `run_summary.json` contains totals per role and per model, and the CLI prints them at the end.

## Alternatives considered

- **Provider-side spend limits only.** Too coarse, and not per run.
- **Hard abort on cap.** Wastes the work already paid for.

## Consequences

- Every LLM call site must declare an estimate. The provider wrapper enforces this.
