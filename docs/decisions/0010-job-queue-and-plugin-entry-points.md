# 0010. Use a SQLite job queue locally, and entry-point plugins for anything the hosted version swaps

- Status: accepted
- Date: 2026-11-19

## Context

The local tool must run as one process with no Redis or Postgres. The future hosted product needs S3, Postgres, a distributed queue, auth and billing, and **core must never depend on cloud-only code**.

Experimental chat fetchers also need to be optional add-ons (ADR 0008).

## Decision

- **Interfaces in core:** `Storage`, `JobStore` (the database), `Queue`, `ChatSource`, `Signal`, `TranscriptionBackend` and `Layout`.
- **Local implementations live in core:**
  - local-disk storage;
  - a SQLite job store;
  - a **SQLite-backed queue** with an in-process worker, so jobs survive restarts.
- **Discovery uses Python entry points** in the groups `buckclips.storage`, `buckclips.queue`, `buckclips.jobstore`, `buckclips.chat_sources`, `buckclips.signals`, `buckclips.transcribers` and `buckclips.layouts`. The configuration selects an implementation by name.
- The private hosted repo ships its own package that registers `s3`, `postgres`, `redis`, etc. It never patches core.
- **Core has no concept of users, auth or billing.** Jobs carry an opaque `owner` string.
- **Heavy work runs in child processes:** downloads, transcription and FFmpeg. Cancelling a job kills them.

## Alternatives considered

- **Redis / ARQ from day one.** An extra service for every local user.
- **Celery.** Heavy, and a poor fit for Apple Silicon local use.
- **Hardcoded `if cloud:` branches.** They leak hosted concerns into open-source code.

## Consequences

- Plugin APIs are public contracts and follow semantic versioning.
- Phase B builds the server on these interfaces. v0.1 (CLI) uses storage, chat sources, signals and transcribers.
