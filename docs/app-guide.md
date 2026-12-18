# App guide

The buckclips web app runs on your own computer with `buckclips serve` (or `docker compose up`) at http://localhost:8765. This guide walks through its screens. For installing it, see [setup](setup.md).

## Screens

The sidebar groups the screens into **Create**, **Library**, **Jobs**, **Live**, **Autopilot** and **Settings**. It also shows the progress of running jobs and whether the app is ready to clip.

### Create

A step-by-step wizard: **Video → Clips → Captions → Review**. Press ⌘↵ (Ctrl+Enter) to generate from any step.

1. **Video.** Paste a YouTube, Twitch or Kick link, or drop a video file. Optionally describe a moment to look for (**Looking for a moment?**) and, under the options, pick **Part of the video** (from and to, such as 1:20:00 to 2:05:00) to clip only that part: only it is transcribed and analysed. Each part is its own project, and clip times are shown in the original video's time.
2. **Clips.** Clip length (auto, short, medium, long), game type (the weight preset: FPS, MOBA, horror, just chatting), and whether to also make 5–10 minute long cuts.
3. **Captions.** Pick a look from the gallery of eleven caption styles (previews of the real thing), or none, and which apps' buttons the captions keep clear of ([safe zones](captions.md#safe-zones)).
4. **Review.** Check the options and the cost cap, then generate.

Without an AI key, the page says so and still works: clips are found from audio, video and chat, with simpler titles.

### A project

Opening a run shows each pipeline step as it runs (download, transcription, signals, detection, ranking, render, packaging), then the clips sorted by score:

- Each clip plays on hover, shows its score and **why** it was picked. "Why this clip" also breaks the score into parts: energy, chat, crowd, talk and, with an AI model, the AI's own score.
- Copy buttons for the title and the post text (description and hashtags), or copy everything at once.
- Download the video and thumbnail.
- Adjust a clip's start and end, title, hook line, caption style or layout, and re-render just that clip.
- **Show app buttons** shades what TikTok, Shorts or Reels cover on top of a short, so you can check nothing important sits under them.
- Long cuts are listed separately.

### Library

Every project, newest first, searchable by video title. Delete a project and its clips from here.

### Jobs

Running and queued jobs with live progress, and the history of finished and failed ones. A failed job shows the error and how to fix it. Cancel a job from here.

### Live

Record a stream while it is live:

- Paste a YouTube Live or Twitch link, or record what OBS sends to `rtmp://127.0.0.1:1935/live`.
- Clips appear while the stream runs: **Drafts** from spikes in the signals, **AI picks**, and **Your clips**.
- **Clip that!** (hotkey C) saves the moment that just happened.
- When the stream ends, **Best of the stream** picks the top moments from the whole session.

See [live streams](live.md) for the details.

### Autopilot

Add a YouTube channel, Twitch channel or playlist with the clip options you want, and how often to check (every 10 minutes to every 24 hours, 30 minutes by default). buckclips clips every new video it posts:

- The first check only remembers what is already there, so a channel's back catalogue is never clipped. You can ask for the newest video to be clipped straight away.
- At most three new videos are queued per check.
- Live streams are skipped until they have finished.
- A failed check shows the error and its fix on the watch.

Autopilot only runs while `buckclips serve` is running.

### Settings

- **API keys.** Paste an Anthropic, Gemini, OpenAI, OpenRouter, Groq, xAI (Grok), DeepSeek or Mistral key. A Groq key enables fast hosted transcription. It is saved in your system keychain (Keychain on macOS), never in a file. Keys in environment variables or `.env` take precedence.
- **AI models.** Switch every model role to Claude or Gemini in one click, or set each role's model.
- **Captions on shorts.** Which apps' buttons and text captions keep clear of, by default.
- **Output.** Resolution, shorts layout, captions, transcription, live and the projects folder.
- **System check.** The same checks as `buckclips doctor` (FFmpeg and captions, encoder, yt-dlp, keys), with a fix for each problem.
- **About.** Version and links.

## Common workflows

**Clip a VOD.** Create → paste the link → keep the defaults → generate. Copy the title and post text of the clips you like and download them.

**Clip every new stream automatically.** Autopilot → add your channel → leave `buckclips serve` running.

**Clip while you stream.** Live → OBS → start streaming from OBS to buckclips as well as your platform. Hit **Clip that!** after a big moment.

**From an AI agent.** Connect the [MCP server](api.md#mcp-server) and ask "clip the best moments of this stream". The job appears in Jobs and Library like any other.

## Open source and hosted

This app is the open-source edition: it runs in your browser, there is no separate desktop app ([ADR 0036](decisions/0036-no-desktop-app.md)). It is everything one person needs to make clips on their own computer, single-user, with no login and your own AI keys ([ADR 0029](decisions/0029-open-core-boundary.md)).

The hosted buckclips Cloud, coming soon, adds what only makes sense when we run it for you: accounts and teams, our AI keys with monthly plans, cloud workers so Autopilot runs around the clock, and large uploads. Posting and scheduling to YouTube, TikTok or Instagram are not part of the open-source edition: you download the clips and post them yourself ([ADR 0013](decisions/0013-no-platform-uploading-in-mvp.md)).
