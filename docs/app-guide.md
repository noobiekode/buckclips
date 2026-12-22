# App guide

The buckclips web app runs on your own computer with `buckclips serve` (or `docker compose up`) at http://localhost:8765. This guide walks through its screens. For installing it, see [setup](setup.md).

## Screens

The sidebar groups the screens into **Create**, **Library**, **Jobs**, **Live**, **Autopilot** and **Settings**. It also shows the progress of running jobs and whether the app is ready to clip.

### Create

Choose a stream type to tune highlight detection. Paste a YouTube, Twitch or Kick link, drop a video file into the form or choose **Upload**. Use **Find a moment** to describe a particular highlight.

Open **Options** to adjust clip length, captions, [safe zones](captions.md#safe-zones), language and long cuts. To process only a section, choose **Part of the video** and enter a range such as 1:20:00 to 2:05:00. Each range creates a separate project and keeps the original video timestamps.

Select **Generate clips** or press Enter in either text field.

Without an AI key, the page says so and still works: clips are found from audio, video and chat, with simpler titles.

With an empty library, choose **Use sample video** to load a 45-second synthetic music visualizer. Generating clips runs a normal job with your selected settings. The sample has no speech.

Under **Options**, save a creator preset to reuse the stream type, length, caption settings, safe zone, long cuts and language. In the editor, **Style** lets you save a brand kit with a caption style and appearance overrides. These named presets and the download naming preference in **Settings → Output** stay in this browser.

### Reviewing and exporting

- In **Library**, search by creator or title, filter projects and sort by date, clip count or title. Copy links or export the filtered project list as JSON. Links require access to the same server.
- In **Jobs**, remaining time refers to the current stage. It appears after at least five seconds of observation and three percentage points of progress.
- In **Trim**, drag the upper handle to change the start and the lower handle to change the end. The red marker tracks playback of the last render. The caption sample approximates appearance using transcript words. Re-render to check the final result.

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
