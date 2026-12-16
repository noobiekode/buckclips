# `buckclips.providers`

**Job:** every LLM call in buckclips goes through here. It chooses the model by **role**, validates the output against a schema, repairs bad output, and enforces the run's **cost cap** ([ADR 0002](../../../docs/decisions/0002-litellm-and-model-roles.md), [ADR 0009](../../../docs/decisions/0009-llm-cost-control.md)).

## Public interface

| Name | What it does |
|---|---|
| `LLM(settings, meter)` | `complete_json(role, stage=, system=, user=, schema=PydanticModel, images=[Image], max_tokens=)` returns a validated model instance. `available(role)` checks credentials without making a call. |
| `CostMeter(settings, log_path)` | Holds pricing (config first, then LiteLLM's map, then a conservative fallback). `reserve()` checks a call before it happens, `record()` logs to `llm_calls.jsonl`, and `summary()` totals by role and model. |
| `meter_from(resources, settings, log_path)` | Returns the run's shared meter (one cap per run, across stages). |
| `Image(path)` | An image attachment, sent as a base64 data URL. |
| `provider_ready(model)` | `(ok, missing_env_vars)` via `litellm.validate_environment`. |
| Errors | `ProviderUnavailableError` (no key), `BudgetExceededError`, `ProviderRefusalError`, `InvalidOutputError`, and the base `ProviderError`. |

## Behaviour

- **Roles, not model names.** `bulk`, `rank`, `vision` and `package` map to LiteLLM model strings in `[models]` config. Code never names a model.
- **JSON in the prompt plus Pydantic validation**, rather than provider structured-output modes. Those modes differ per provider, and forced tool use is rejected by recent Claude models. This approach works with every LiteLLM provider.
- **Repair loop.** Up to 2 retries that state the validation error but never echo the bad output. Truncated output (`finish_reason=length`) is not retried, because the same request would truncate again.
- **Refusals** (`content_filter`) raise `ProviderRefusalError` and are not retried.
- **Budget.** Each call reserves its *worst case* (`max_tokens` of output, since thinking tokens count as output) before it is sent. If that would exceed the cap, it raises `BudgetExceededError`, and stages degrade to signal-only results for anything not yet reviewed.
- **No sampling parameters** (`temperature`, `top_p`) are sent, because newer models reject them. `drop_params=True` strips anything else a provider doesn't support.
- **The call log** (`llm_calls.jsonl`) records stage, role, model, status, tokens, cost and duration. It **never records prompt or response content.**
