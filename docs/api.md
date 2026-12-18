# API reference

The local web app (`buckclips serve`) is a JSON API plus the UI on top of it. Anything the UI does, a script can do too. The MCP server (`buckclips mcp`) gives AI agents the same powers through tools.

- **Base URL:** `http://127.0.0.1:8765/api/v1`
- **Interactive docs:** http://127.0.0.1:8765/docs (OpenAPI, try requests in the browser)
- **Authentication:** none. The server listens on 127.0.0.1 only, answers only to `localhost`/`127.0.0.1` host names, and refuses state-changing requests from other web origins, so a page you have open in your browser can't start jobs. Don't expose it to a network ([security](https://github.com/noobiekode/buckclips/blob/main/server/README.md#security)).

The hosted buckclips Cloud adds accounts and a public API with keys; this reference covers the open-source local API.

## Quick example

```bash
API=http://127.0.0.1:8765/api/v1

# Start a run
curl -s -X POST $API/runs -H 'content-type: application/json' \
  -d '{"source": "https://www.youtube.com/watch?v=...", "clip_length": "short", "max_cost": 0.5}'
# -> {"id": "<job id>", ...}

# Follow its progress (server-sent events)
curl -N $API/jobs/<job id>/events

# List the clips when it's done
curl -s $API/projects/<project id>
```

## Endpoints

### Health and settings

| Method and path | Purpose |
|---|---|
| `GET /health` | `ok`, version, edition and feature flags (`live`, `local_paths`, `upload`, `autopilot`) |
| `GET /settings` | What Settings shows: providers, models, output options. Never key values |
| `PUT /settings/keys/{provider}` | Save an AI key in the system keychain (local edition only) |
| `DELETE /settings/keys/{provider}` | Remove a saved key |
| `PUT /settings/captions` | Save the default safe zone (`{"safe_zone": "tiktok"}`) |
| `PUT /settings/models` | Set the model for each role, or switch all roles to one provider |
| `GET /doctor` | The `buckclips doctor` checks, with fixes |

### Runs and uploads

| Method and path | Purpose |
|---|---|
| `PUT /uploads/{filename}` | Upload a video; the request body is the file. Returns `upload:<id>` to use as a run's `source` |
| `POST /runs` | Run the pipeline on a URL, an upload or a local path. Returns the job (202) |

`POST /runs` body:

| Field | Type | Meaning |
|---|---|---|
| `source` | string, required | Video URL, `upload:<id>`, or a path on this computer |
| `clip_length` | `auto` \| `short` \| `medium` \| `long` | Target length of the shorts |
| `long_cuts` | bool | Also make 5–10 minute 16:9 cuts |
| `preset` | string | Genre weight preset, e.g. `fps`, `moba`, `horror`, `chatting` |
| `caption_style` | a style id or `none` | Caption look ([the eleven styles](captions.md#styles), e.g. `bold`, `punch`, `neon`), or no captions |
| `safe_zone` | `all` \| `tiktok` \| `shorts` \| `reels` \| `none` | Keep shorts' captions and hook clear of these apps' buttons ([safe zones](captions.md#safe-zones)); default: the setting |
| `llm` | bool (default true) | Use the AI model to rank clips when a key is set |
| `max_cost` | number | AI spend cap in USD for this run (`0` = no cap) |
| `language` | string | Spoken language code, e.g. `hi`; detected when unset |
| `max_height` | int | Highest resolution downloaded and rendered (default 1080) |
| `facecam` | string | `x,y,w,h`, `none` or `auto` |
| `chat_file` | string | A chat replay file on this computer |
| `until` | string | Stop after this stage |
| `force` | bool | Run every stage again even when cached |

### Projects and clips

| Method and path | Purpose |
|---|---|
| `GET /projects` | All projects |
| `GET /projects/{id}` | One project: stages, clips with score, why, plan and files, facecam, live state |
| `DELETE /projects/{id}` | Delete a project and its clips |
| `GET /projects/{id}/files/{path}` | Any file inside the project, with HTTP ranges so videos can seek |
| `GET /projects/{id}/transcript?start=&end=` | The words in a time window |
| `GET /projects/{id}/plans/{clip}` | A clip's edit plan |
| `PUT /projects/{id}/plans/{clip}` | Change `start`, `end`, `title`, `caption`, `hashtags`, `hook`, `caption_style` or `layout` (`fit`, `crop`, `stacked`, `inset`) |
| `POST /projects/{id}/render` | Re-render the clips whose plans changed |

A live session's clips and its best-of are sub-projects: add `?sub=<folder>` to the plan, transcript and render endpoints.

### Live

| Method and path | Purpose |
|---|---|
| `POST /live` | Start a session: `{"url": "..."}` for YouTube Live or Twitch, or `{"obs": true}`. Optional `minutes`, `no_chat`, `no_clips`, `max_height` |
| `POST /projects/{id}/clip` | "Clip that!": save the moment that just happened |
| `POST /projects/{id}/stop` | End the session |
| `POST /projects/{id}/best-of` | Pick the best moments of the whole session |

### Autopilot

| Method and path | Purpose |
|---|---|
| `GET /autopilot` | All watches |
| `POST /autopilot` | Watch a channel: `url`, `options` (as in a run), `every_min` (10–1440, default 30), `backfill` (0–3 newest videos to clip now) |
| `PUT /autopilot/{id}` | Pause or resume (`enabled`), change `every_min` or `options` |
| `DELETE /autopilot/{id}` | Stop watching |
| `POST /autopilot/{id}/check` | Check now |

### Jobs and events

| Method and path | Purpose |
|---|---|
| `GET /jobs` | Recent jobs |
| `GET /jobs/{id}` | One job: status, progress, result or error with a fix hint |
| `POST /jobs/{id}/cancel` | Cancel a job |
| `GET /jobs/{id}/events` | Server-sent events for one job's progress; resumes with `Last-Event-ID` |
| `GET /events` | Server-sent events whenever the job list changes |

## MCP server

`buckclips mcp` is a [Model Context Protocol](https://modelcontextprotocol.io) server over stdio. It uses the same job store as the web app, so jobs an agent starts appear in the app too.

### Connect an agent

The MCP server runs on your computer and talks to its client over stdio, so it works with clients that can start a local command. Replace `/path/to/buckclips` with your clone's folder. The first call may take a moment while `uv` prepares the environment.

**Claude Code**

```bash
claude mcp add buckclips -- uv run --directory /path/to/buckclips buckclips mcp
```

Then ask: "Use buckclips to clip the best moments of https://…".

**Claude Desktop**

1. Open Claude Desktop → Settings → Developer → Edit Config. This opens `claude_desktop_config.json`.
2. Add the `buckclips` entry below under `mcpServers` and save.
3. Restart Claude Desktop. The buckclips tools appear in the tools menu.

```json
{
  "mcpServers": {
    "buckclips": {
      "command": "/opt/homebrew/bin/uv",
      "args": ["run", "--directory", "/path/to/buckclips", "buckclips", "mcp"]
    }
  }
}
```

Desktop apps don't read your shell's `PATH`, so give the full path to `uv` (`which uv` prints it).

**Cursor, Windsurf and other local MCP clients**

Add the same entry to `~/.cursor/mcp.json` (all projects) or `.cursor/mcp.json` (one project). Other clients take the same command and arguments in their own MCP settings.

**n8n, scripts and curl**

Use the [REST API](#endpoints) instead of MCP: `POST /runs` to start, `GET /jobs/{id}` or the events stream to follow, `GET /projects/{id}` for the clips. n8n's HTTP Request node works if n8n runs on the same computer, since the API only answers on `127.0.0.1`.

**claude.ai and ChatGPT**

Web apps need an MCP server they can reach on the internet. That is the hosted buckclips Cloud MCP (coming soon): add one URL as a custom connector, sign in, and the tools appear in every chat. The open-source server stays on your computer on purpose, because it has no login.

### Tools

| Tool | What it does |
|---|---|
| `make_clips` | Clip a link or a local file (optionally with a `caption_style` and `safe_zone`) and wait for the result, reporting progress |
| `list_projects` | The projects made so far |
| `get_clips` | A project's clips: title, score, why, files |
| `edit_clip` | Trim, retitle or change the caption style of a clip and re-render it |
| `list_caption_styles` | The caption looks, with a one-line description each |
| `job_status` | A job's status and progress |
| `cancel_job` | Cancel a job |
| `check_setup` | Whether FFmpeg, captions, transcription and AI keys are ready, each with a fix, plus the stream types |
| `export_clip` | Copy a clip's video, thumbnail and post text to a folder the user chose |
| `delete_project` | Delete a project and its files; refuses unless called with `confirm: true` after the user asked |

### Easiest setup: Settings → AI agents

The web app's **Settings → AI agents (MCP)** shows the exact command for Claude Code and the config block for Claude Desktop and Cursor, filled in for this computer (the right Python, projects folder and FFmpeg), with copy buttons. It's the same in the desktop app, where there's no `uv` or checkout to point at. The API behind it is `GET /agents`. Each tab has a **Test** button: it starts the command exactly as your agent would (or opens `/mcp` for HTTP), does the MCP handshake and lists the tools, so you know the snippet works before you paste it. The API behind it is `POST /agents/test` with `{"transport": "stdio"}` or `"http"`; it answers `{ok, seconds, tools, error}` and changes nothing.

### Over HTTP (`buckclips serve --mcp`)

`buckclips serve --mcp` also serves MCP over Streamable HTTP at `/mcp`, on the same port as the app, sharing its projects and job queue:

```bash
uv run buckclips serve --mcp
claude mcp add --transport http buckclips http://localhost:8765/mcp
```

It's off by default and answers only on this computer, behind the same Host and Origin checks as the rest of the local server, so a web page you have open can't use it. It has no login: don't publish the port. A hosted MCP with sign-in (for claude.ai and ChatGPT) belongs to buckclips Cloud.
