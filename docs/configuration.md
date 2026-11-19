# Configuration

> This page is generated from the settings model once `buckclips.config` lands (milestone A1). Until then it describes the layering only.

Settings are layered, lowest to highest precedence ([ADR 0017](decisions/0017-configuration-system.md)):

1. Built-in defaults (`core/buckclips/defaults.toml`).
2. User config: `~/.config/buckclips/config.toml` (macOS: `~/Library/Application Support/buckclips/config.toml`).
3. Project config: `./buckclips.toml`, or `--config PATH`.
4. Environment: `BUCKCLIPS_<SECTION>__<KEY>`, also read from `.env`.
5. CLI flags.

API keys are read only from the environment; see [`.env.example`](../.env.example).
