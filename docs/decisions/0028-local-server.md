# 0028. Local server: jobs in child processes, localhost-only API, UI built on demand

- Status: accepted (implementation of ADR 0010 and 0014 for Phase B)
- Date: 2026-11-24
- Related: 0001, 0010, 0014, 0020, 0027

## Context

Step 3 of the plan is a local web UI: paste a link or start a live session, watch progress, browse and copy clips. ADR 0014 chose FastAPI serving a static Next.js export under a versioned `/api/v1`; ADR 0010 chose a SQLite job queue and child processes for heavy work. This ADR fixes the details.

## Decision

- **Package:** a third workspace member, `server/` (distribution `buckclips-server`, import `buckclips_server`). Core never imports it (ADR 0001). `buckclips serve` (CLI) starts it.
- **Jobs:** a SQLite table in the workspace root (`.buckclips/jobs.sqlite`): kind (`run`, `render`, `best_of`, `live`, `clip`), parameters, status (`queued`, `running`, `done`, `failed`, `cancelled`), project id, timestamps, error, last progress. One worker thread takes jobs in order and runs each in a **child process** (spawn), which calls the same core functions the CLI uses and sends progress events back over a pipe. Cancel kills the child (and with it FFmpeg, yt-dlp, transcription). On start-up, jobs left `running` by a crash are marked `failed` ("interrupted"). Live sessions are long-running jobs too; "clip that" talks to them through the session's request files (ADR 0027).
- **API** (`/api/v1`, JSON, Pydantic models, OpenAPI generated): health; projects (list, detail with stages, clips with packaging, facecam, live state); project files (videos, thumbnails, timeline) with HTTP range support and workspace path checks; jobs (create, list, get, cancel, **server-sent events** for progress); settings and provider readiness (never key values). Breaking changes go to `/api/v2`.
- **Security (local):** bind 127.0.0.1 only. Reject requests whose `Host` isn't `127.0.0.1`/`localhost`, and state-changing requests whose `Origin` isn't the server's own, against DNS-rebinding and cross-site requests from web pages. No accounts or auth locally (ADR 0010); the desktop app adds a per-launch token.
- **API keys:** the UI shows whether each provider is ready and how to set keys; it doesn't write keys yet. Storing keys safely (the OS keychain) comes with the desktop app; writing plain-text files from a web page isn't worth the risk now.
- **UI delivery:** the built UI is served from `buckclips_server/static/`. Release builds include it. From a git clone, `buckclips serve` builds it once if Node/pnpm is present (or says how), so a clone never commits minified build output.

## Alternatives considered

- **Jobs in threads:** no reliable cancel (Python threads can't be killed) and a crash in a native library takes the server down.
- **Committing the built UI:** works without Node, but every UI change becomes an unreadable diff.
- **Plain HTML instead of Next.js:** no build step, but the editor (Phase C) and the hosted product want React (ADR 0014).

## Consequences

- The CLI keeps working on its own; the server is a front-end over the same core functions.
- One job runs at a time locally (a laptop can't do more usefully); the queue makes that visible instead of overloading the machine.

## Amendment (2026-12-16, implementation)

- **Two lanes instead of one worker:** `live` (one live session) and `work` (everything else, in order). A live session lasts hours; with one lane it would block every run.
- **Events and commands live in the job store** (`job_events`, `job_commands`), not in server memory. SSE readers poll the store; cancel, "stop" and "clip that!" are commands the worker picks up within half a second. This is what lets the hosted edition (ADR 0029) run workers in other processes with a Postgres store, and it survives a server restart.
- **Progress events are thinned** to about 2.5 per second per job; stage starts and ends are always kept.
- **A cancelled or crashed job** marks its project's running stages as failed (`buckclips.pipeline.mark_interrupted`), so the project can be resumed and doesn't look busy forever.
- **Uploads** (`PUT /api/v1/uploads/{name}`, streamed to disk) were added alongside local paths, because the hosted edition can't read paths and a browser can't give one.
