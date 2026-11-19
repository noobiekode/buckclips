# 0014. Serve the web UI as a static Next.js export behind a versioned HTTP API

- Status: accepted
- Date: 2026-11-19
- Answers: Open Question Q10

## Context

The local web UI comes after the CLI. Local users shouldn't need to run two servers or keep Node installed. A mobile app may arrive in 2–3 months, so the API must be clean and versioned now. The hosted product may deploy the frontend separately.

## Decision

- `web/` is Next.js, built with `output: "export"` (static, no server-side rendering).
- `buckclips serve` (FastAPI) serves the built files alongside the API, from one process and one port.
- Release wheels include the pre-built UI, so end users never need Node.
- **All endpoints live under `/api/v1/`**, with these rules:
  - Breaking changes get `/api/v2/`.
  - The schema is OpenAPI, generated from Pydantic models and committed (`docs/api/openapi-v1.json`). A CI check flags breaking diffs.
  - Responses never embed UI concerns.
  - Auth is pluggable middleware; there is no local auth.
- Progress is pushed with Server-Sent Events, and polling endpoints exist for clients without SSE.

## Alternatives considered

- **Next.js server mode.** Needs Node at runtime locally.
- **HTMX / Jinja UI.** Simpler, but the editor (Phase C) needs a rich client, and the hosted version will want React.

## Consequences

- No Next.js server features (server actions, server-side rendering). Data fetching is client-side against `/api/v1`.
