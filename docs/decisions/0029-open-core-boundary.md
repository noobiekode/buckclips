# 0029. Open core: what is open source and what the hosted product adds

- Status: accepted (owner confirmed 2026-12-16: the open repository stays MIT; `cloud/` stays private)
- Date: 2026-12-16
- Related: 0001, 0010, 0013, 0014, 0028; supersedes the original plan's D1 recommendation

## Context

The owner wants two things from one codebase:

1. an open-source edition that is good enough to be among the top five open-source AI clippers on GitHub, and
2. a hosted, paid product ("buckclips Cloud") with accounts, a database, managed AI and a polished UI, which competes with OpusClip-style tools.

ADR 0010 already says core never depends on cloud code and the hosted version plugs in through interfaces. This ADR draws the line feature by feature.

## Decision

**Rule of thumb:** everything one person needs to make great clips on their own computer is open source. What only makes sense when *we* run it for many people (accounts, shared infrastructure, paying for AI on their behalf, team features, publishing on their behalf) is the hosted product.

### Open source (MIT): `core/`, `cli/`, `server/`, `web/`

- The whole engine: ingest (yt-dlp, local files, chat), transcription, multi-signal detection, LLM ranking and vision review, edit plans, rendering, captions, facecam layouts, packaging, live clipping (record, chat, drafts, smart windows, "clip that!", best-of).
- The CLI.
- The local web app (`buckclips serve`): paste a link or upload a file, live sessions, progress, clip gallery with copy and download, the clip editor (trim, text, layout, caption style), settings and environment checks. Single user, no login, 127.0.0.1 only.
- A Docker image and `docker compose up` for running it on your own machine or server.
- Bring your own AI key, any LiteLLM provider.
- The extension points (ADR 0010): storage, job store, auth hook, chat sources, signals, transcribers.

### Hosted only (proprietary): `cloud/`, a separate private repository

- Accounts, sign-in, sessions, password reset; later teams and roles.
- Postgres for users, projects, jobs and job events; separate worker processes; object storage (S3/R2) when one machine isn't enough.
- Managed AI: our keys, per-user spend tracking, plans with monthly minute quotas.
- Billing and plans (merchant of record; provider decided by the owner).
- Large uploads, retention policies, abuse and copyright (DMCA) handling, admin tools.
- Publishing and scheduling to YouTube/TikTok/Instagram (ADR 0013 keeps it out of core), brand kits and caption templates per workspace, analytics, a public API with keys.

### How the code stays one codebase

- The open `server` package exposes the seams the hosted product needs: who the current user is (an `owner` resolver, `local` by default), where an owner's projects live, the job store (SQLite here; the hosted package provides Postgres), and extra routers.
- `cloud/` imports `buckclips` and `buckclips_server`, builds the app with its own implementations and adds its routes. It never patches core.
- `cloud/` is its own git repository nested in the working copy and listed in the open repository's `.gitignore`, so publishing the open repository can never include it. It moves to a private remote when the owner creates one.

### Licence

- The open repository stays **MIT**. Anyone may use, fork and build on it, commercially too.
- What is not given away is kept out of the open repository instead of restricted by licence: `cloud/` is a separate private repository (accounts, billing, managed keys, hosted infrastructure).

## Alternatives considered

- **Everything open (D1 as first written in the original plan).** Simple, but the hosted product would have nothing a self-hoster can't run, and the paid desktop app was the only revenue. Still possible later: moving a hosted feature into the open edition is easy; the reverse isn't.
- **A noncommercial or source-available licence for the open repository** (PolyForm Noncommercial, BSL 1.1, a creator licence). Considered on 2026-12-16 and rejected: it would block streamers who earn from their clips, stop the project being "open source", and keeping `cloud/` private already protects the hosted product.
- **A crippled open edition (no live clipping, no editor).** It would not reach the top five, and live clipping is the headline differentiator that brings people to the hosted product.
- **One repository with a `cloud/` folder under a different licence.** One mistaken publish leaks it.

## Consequences

- The open edition's README sells the full engine; the hosted product sells convenience (no setup, no GPU, no keys, teams, publishing).
- Server seams are public contracts; changing them is a breaking change for `cloud/`.
- Security work in the open server (Host/Origin checks, path checks) protects both editions.
