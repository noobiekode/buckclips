# 0020. Keep API keys out of every output by redacting at the sinks

- Status: accepted
- Date: 2026-11-19

## Context

API keys live only in the environment (`.env` is loaded into it and is git-ignored); `Settings` never holds them, so `buckclips config show` is safe. The remaining leak paths are indirect. A provider error can quote the key back (`Incorrect API key provided: sk-…abcd`), and that text flows into `manifest.json` (stage errors), `llm_calls.jsonl`, `selection.json` notes, warnings, log records and the terminal. Libraries such as LiteLLM also log on their own.

## Decision

Redact at the **sinks**, not at each call site. `buckclips.redact.redact()` replaces:

- the values of secret-looking environment variables (`*API_KEY`, `*_TOKEN`, `*_SECRET`, `*PASSWORD`, `*ACCESS_KEY`, at least 8 characters), and
- key-shaped tokens (Anthropic, OpenAI, OpenRouter, Groq, Google, xAI, Hugging Face, `Bearer …`), so partial keys and keys that aren't in the environment are caught too.

It is applied in:

- `write_text_atomic`, through which every artifact and HTML file is written;
- the `llm_calls.jsonl` writer;
- `StageContext.warn` / `mark_partial` and the runner's stage error;
- provider errors, **before** truncation, so a cut key can't fall under the pattern length;
- every log record, through a log-record factory installed by the CLI (handler filters would miss handlers that libraries attach themselves);
- the CLI's error output.

LiteLLM's debug banners are switched off (`suppress_debug_info`).

## Alternatives considered

- **Redact at each call site:** easy to forget at the next new call site; the sinks are few and stable.
- **`SecretStr` in settings:** keys aren't in settings, so this guards nothing.
- **Never persisting provider error text:** loses the reason a run degraded, which users need.

## Consequences

- A new sink (a server response, a new log file) must call `redact()`. The test `test_rank_stage_never_writes_api_key` scans every file a failing rank stage writes.
- Redaction costs one regex pass per artifact write, which is negligible next to the work that produced the artifact.
- Text that happens to look like a key (for example `sk-` followed by 20+ characters in a transcript) is masked. This is acceptable.
