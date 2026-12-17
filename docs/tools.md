# Free tools

Small jobs that don't need highlight detection. They use the same engine as everything else: local transcription, your caption style and safe zone, FFmpeg rendering.

## Caption a whole video

```bash
buckclips caption my-video.mp4            # 9:16 short with burned-in captions
buckclips caption my-video.mp4 --shape long --srt   # 16:9, plus subtitles.srt
```

No moments are picked: the whole video becomes one clip (`clips/full/video.mp4`), with word-by-word captions, a title and a thumbnail. `--shape short` reframes to 9:16 (facecam stacked over gameplay when one is found, captions clear of the app buttons); `--shape long` keeps a 16:9 cut. Links work too. Best for videos up to a few minutes; for long streams use `buckclips run`, which finds the moments.

Under the hood it transcribes, writes a `selection.json` holding the whole video as the one chosen clip, then runs the usual layout, plan, render and package stages, so the clip can be edited and re-rendered like any other (`plans/full.json`, `buckclips render`).

## Subtitles (SRT, WebVTT)

```bash
buckclips subtitles <project>               # subtitles.srt for the whole video
buckclips subtitles <project> --vtt         # subtitles.vtt
buckclips subtitles <project> --clip s01    # clips/s01/captions.srt, in the clip's own time
```

Cues hold up to about 42 characters and 8 words and break at pauses and sentence ends. A clip's subtitles include your hand edits and romanized Hinglish, like its burned-in captions.
