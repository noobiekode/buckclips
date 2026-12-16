# buckclips-server

The local web app behind `buckclips serve`: a versioned JSON API (`/api/v1`), a job queue whose jobs run in child processes, server-sent progress events, and the built web UI. See [ADR 0028](../docs/decisions/0028-local-server.md) and [ADR 0029](../docs/decisions/0029-open-core-boundary.md).

```bash
uv run buckclips serve                 # http://127.0.0.1:8765 (builds web/ the first time)
uv run buckclips serve --build-ui      # rebuild the UI after changing web/
uv run buckclips serve --dev-origin http://localhost:3000   # with `pnpm dev` in web/
```

The interactive API docs are at `/docs` while it runs.

## Modules

| Module | What it does |
|---|---|
| `app.py` | Routes, the Host/Origin checks, `AppOptions` (the seams a hosted edition plugs into) |
| `jobs.py` | `JobStore` protocol, `SQLiteJobStore`, `JobManager` (lanes, child processes, cancel, commands) |
| `worker.py` | What runs inside a job's child process; calls `buckclips.actions` and `LiveRun` |
| `projects.py` | Read-only views of project folders for the UI |
| `ui.py` | Builds `web/` into `buckclips_server/static` |
| `mcp_server.py` | `buckclips mcp`: MCP tools for AI agents, on the same job store |

## API overview

| Method and path | Purpose |
|---|---|
| `GET /health` | Version, edition and feature flags |
| `GET /settings`, `GET /doctor` | What the UI shows in Settings (never key values) |
| `GET /projects`, `GET /projects/{id}`, `DELETE /projects/{id}` | Project list, detail (stages, clips with score/why/plan, facecam, live state) |
| `GET /projects/{id}/files/{path}` | Any file inside the project, with HTTP ranges (videos seek) |
| `GET /projects/{id}/transcript?start&end` | Words in a time window (for trimming) |
| `GET`/`PUT /projects/{id}/plans/{clip}` | Read or edit a clip's plan: times, text, caption style, layout |
| `POST /projects/{id}/render` | Re-render changed clips |
| `POST /projects/{id}/clip`, `/stop`, `/best-of` | Live: "clip that!", end the session, best of the stream |
| `PUT /uploads/{filename}` | Upload a video (the body is the file); returns `upload:<id>` |
| `POST /runs` | Run a URL, an upload or a local path, with options |
| `POST /live` | Start a live session (URL or OBS) |
| `GET /jobs`, `GET /jobs/{id}`, `POST /jobs/{id}/cancel` | Jobs |
| `GET /jobs/{id}/events`, `GET /events` | Server-sent events: one job's progress; job-list changes |

Sub-projects (a live session's clips, its best-of) are addressed with `?sub=<folder>` on the plan, transcript and render endpoints.

## Security

It listens on 127.0.0.1 and answers only to `localhost`/`127.0.0.1` host names (no DNS rebinding). State-changing requests from other origins are refused, so a web page you have open can't start jobs. There is no login: don't expose it to a network. Use `--allow-host` only on a network you trust.
