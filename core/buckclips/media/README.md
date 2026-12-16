# `buckclips.media`

**Job:** everything that touches the ffmpeg/ffprobe binaries directly: finding them, describing media files, picking an encoder, and escaping values for filtergraphs. Other modules build FFmpeg arguments, but run them through here.

## Public interface

| Name | What it does |
|---|---|
| `find_tools(ffmpeg=None, ffprobe=None) -> FFmpegTools` | Locates the binaries. It prefers known full builds with libass, such as Homebrew's keg-only `ffmpeg-full`, over a plain `ffmpeg` on PATH. Reports version, filters and encoders. |
| `FFmpegTools.has_libass` / `.missing_filters()` | Capability checks used by `doctor` and the renderer. |
| `run_ffmpeg(tools, args)` | Runs ffmpeg without a shell. Raises `MediaToolError` with the tail of the log. |
| `run_ffmpeg_progress(tools, args, duration, fn)` | Same, reporting encoded fraction from `-progress pipe:1`; returns the stderr log (e.g. for loudnorm measurements). |
| `probe_media(tools, path) -> MediaInfo` | Uses ffprobe to get duration, video stream (display size after rotation, fps, VFR flag) and audio streams (flagging commentary and dub tracks). |
| `select_encoder(tools, cache_dir, requested="auto") -> EncoderChoice` | Tries VideoToolbox, then NVENC/QSV, then libx264 with a real 1-second encode, and caches the result per ffmpeg build. `EncoderChoice.video_args(quality=...)` gives the encoder flags. |
| `escape_filter_value(s)` | Escapes a value (usually a path) for **both** filtergraph parsing levels. |

## Notes

- Transient probe failures are not cached: "out of memory" or "busy" might succeed later.
- Never build filter strings with raw paths. Always use `escape_filter_value`. The test suite renders a file named `it's [a]: clip, v1; final.mp4` to prove the escaping works.
