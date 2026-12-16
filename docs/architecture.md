# Architecture

buckclips turns a long stream or VOD into short and long clips. It is a **Python library** (`buckclips`, in `core/`), with thin front-ends on top:

- the **CLI** (`cli/`);
- an HTTP **server** with a job queue (`server/`): `buckclips serve` for the web app, and `buckclips mcp` for AI agents;
- a **web app** (`web/`), a static Next.js export served by the server.

The hosted, multi-user edition lives in a separate private repository. It reuses the server through its seams: owner, job store, project folders and extra routers. See [ADR 0029](decisions/0029-open-core-boundary.md).

## The big picture

```mermaid
flowchart TB
  subgraph Frontends
    CLI[cli/ Typer]
    SRV[server/ FastAPI + worker]
    WEB[web/ Next.js static export]
  end
  WEB -->|/api/v1| SRV
  CLI --> RUN
  SRV --> RUN
  subgraph core["core/ (buckclips)"]
    RUN[pipeline.run_pipeline]
    RUN --> ING[ingest] --> TR[transcribe] --> SIG[signals] --> DET[detect] --> LAY[layout] --> REN[render] --> PKG[package]
    PROV[providers<br/>LiteLLM by role] -.-> DET
    PROV -.-> PKG
    MEDIA[media<br/>ffmpeg / ffprobe] -.-> ING & SIG & LAY & REN
    MODELS[models<br/>Pydantic artifacts]
  end
  subgraph Adapters["Adapters (entry-point plugins)"]
    ST[storage: local / S3]
    DB[jobstore: SQLite / Postgres]
    Q[queue: SQLite / Redis]
    CH[chat sources]
  end
  RUN --- Adapters
```

## Principles

| Principle | Why | ADR |
|---|---|---|
| Stages read and write JSON artifacts in a project workspace | Any stage can be re-run alone; caching is exact | [0003](decisions/0003-artifact-pipeline-and-workspace.md) |
| Each clip is an `EditPlan` | Editing means changing JSON and re-rendering | [0004](decisions/0004-edit-plan-format.md) |
| One FFmpeg command per clip; encoders are probed | Fast on laptops; keeps 60 fps; no A/V drift | [0005](decisions/0005-ffmpeg-only-rendering.md) |
| LLMs are chosen by role, with prices and models in config | Any provider; cost control | [0002](decisions/0002-litellm-and-model-roles.md), [0009](decisions/0009-llm-cost-control.md) |
| Optional inputs degrade gracefully | Chat, keys and GPUs are often missing | [0008](decisions/0008-chat-sources.md) |
| The hosted product extends core via plugins | Core never depends on cloud code | [0010](decisions/0010-job-queue-and-plugin-entry-points.md) |

## Project workspace

Each source gets a folder (default `./buckclips-projects/<project_id>/`):

```
manifest.json          stage status, cache keys, timings
source.json            metadata (title, duration, chapters, heatmap, …)
media/                 audio.wav, proxy.mp4, source or downloaded ranges
chat.json              normalised chat (if any)
transcript.json        words with timings
signals/*.json         one time series per signal
timeline.json          fused highlight score
candidates.json        candidate spans with "why"
plans/<clip>.json      edit plans
clips/<clip>/          rendered video, thumbnail, metadata.json, post.txt
llm_calls.jsonl        every LLM call: model, tokens, cost (no content)
run_summary.json       totals, warnings, partial-result reasons
```

The data flow and each artifact's schema are described in [pipeline.md](pipeline.md).
