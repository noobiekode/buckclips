# 0017. Configure through one typed Settings model, layered from TOML, environment and flags

- Status: accepted
- Date: 2026-11-19

## Context

Configuration duplicated between argparse and an API adapter drifts. We need one settings model shared by the CLI, server and library users, with defaults that live in config, not in code. That includes model names (ADR 0002).

## Decision

- `buckclips.config.Settings` is a Pydantic model with nested sections: `ingest`, `transcribe`, `signals`, `detect`, `layout`, `render`, `captions`, `package`, `models`, `pricing`, `cost`, `chat` and `paths`.
- **Precedence**, lowest to highest:
  1. `core/buckclips/defaults.toml` (shipped in the package);
  2. the user config `~/.config/buckclips/config.toml` (platform equivalent via `platformdirs`);
  3. the project config `./buckclips.toml`, or `--config PATH`;
  4. environment variables `BUCKCLIPS_<SECTION>__<KEY>`, plus `.env` loaded at startup;
  5. explicit CLI flags or API request fields.
- API keys are **never** in TOML defaults. LiteLLM reads them from the environment (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, …).
- `buckclips config show` prints the effective settings, with secrets redacted, and where each value came from.

## Alternatives considered

- **YAML.** It needs an extra dependency, and TOML is in the standard library from Python 3.11.
- **Pure environment variables.** Unreadable for nested scoring weights.

## Consequences

- `docs/configuration.md` is generated from the model's field descriptions, so docs and code can't drift. The generator is checked in CI.
