# 0035. Alerts: Discord, Telegram and a signed webhook when clips are ready

- Status: accepted
- Date: 2026-12-17
- Related: 0020 (secret redaction), 0028 (local server), 0030 (Autopilot), 0034 (live Autopilot)

## Context

With Autopilot, clipping happens while nobody is looking. People need to hear when clips are ready, and power users want to hand the result to their own automations (n8n, Zapier).

## Decision

- Three optional channels in `buckclips.alerts`: a Discord channel webhook, a Telegram bot message, and a JSON POST to any URL. They share one `Alert` (event, title, clip count, best three clips, link, error and hint) and render it themselves.
- Events: `clips_ready` (a run made clips), `run_failed`, `live_ended`. The local server sends them from `JobManager.on_finished` for `run` and `live` jobs, in a background thread, so the job queue never waits on the network. Runs with no clips and cancelled jobs send nothing.
- The webhook carries `X-Buckclips-Event` and, with a secret, `X-Buckclips-Signature: sha256=<HMAC-SHA256 of the body>`, the scheme GitHub and Stripe use.
- The Discord URL and the Telegram token are credentials. Values saved from Settings go to the OS keychain under the same service as AI keys (`apikeys.save_secret`), environment variables win, and redaction covers `*_WEBHOOK_URL` variables plus the shapes of Discord webhook URLs and Telegram bot tokens.
- Sending never raises into the caller: every channel's outcome is returned, with a redacted error. Settings has a test button per channel.
- Hosted mode (`allow_local_paths` off) offers no alert settings: there, alerts belong to accounts and are the hosted product's job.

## Consequences

- No new dependencies (standard-library HTTP).
- Discord mentions are disabled in messages, so a video title can't ping a server.
- Only the local server sends alerts; CLI runs don't. A CLI flag can come later if asked for.
