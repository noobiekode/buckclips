# 0002. Call LLMs through LiteLLM, selected by role in config

- Status: accepted
- Date: 2026-11-19

## Context

Users must be able to use any AI provider by adding a key, with Claude as the default. Different pipeline steps need very different amounts of capability:

- scoring hundreds of transcript windows is bulk, cheap work;
- final ranking and frame review need judgment and vision.

The product owner asked for **no model names hardcoded in code**.

## Decision

- All LLM calls go through `buckclips.providers`, which wraps **LiteLLM** (`litellm.completion`).
- Code asks for a model by **role**, never by name. The roles are:
  - `bulk`: window scoring and metadata drafts;
  - `rank`: final comparative ranking;
  - `vision`: frame review;
  - `package`: titles, captions and hashtags.
- Each role is mapped to a LiteLLM model string in configuration. The shipped defaults are in `core/buckclips/defaults.toml`:
  - `bulk` and `package` → a Haiku-class Claude model;
  - `rank` and `vision` → a Sonnet-class Claude model.
- Users override the mapping in `buckclips.toml` or with `BUCKCLIPS_MODELS__RANK=...`.
- Every response must match a Pydantic schema. The wrapper does four things:
  - **validation and repair:** a bad response is re-asked with the validation error;
  - **token preflight:** the request is refused, never silently truncated;
  - **refusals:** a content-policy refusal is treated as deterministic, not retried;
  - **run metadata:** each call records model, tokens, cost, duration and status, but not content.

## Alternatives considered

- **Anthropic SDK only.** This breaks the "any provider" requirement.
- **Pydantic-AI.** It is a good fit, but has a smaller provider list and needs more glue for vision and cost tracking.
- **Hand-rolled OpenAI-compatible client**. We would end up maintaining provider quirks ourselves.

## Consequences

- Model prices for new models may be missing from LiteLLM's cost map, so `defaults.toml` carries a `[pricing]` table that overrides or extends it (see ADR 0009).
- The `temperature` parameter must not be sent to models that reject it, and newer Claude APIs reject sampling parameters. The wrapper sends only parameters the config sets explicitly.
