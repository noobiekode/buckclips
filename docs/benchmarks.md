# Benchmarks

Measured in the end-to-end test of 2026-12-18 on a **MacBook Pro, Apple M1 Pro, 16 GB**, with FFmpeg 9.1 (VideoToolbox encoding) and mlx-whisper (large-v3 turbo) on the GPU. Times are wall-clock, end to end, unless a row says otherwise. Your numbers will vary with the machine, the network and the video.

## Speed

| What | Video | AI | Time |
|---|---|---|---|
| Transcription (talk) | 15-minute podcast part | — | 2 min 24 s (about 6× real time) |
| Transcription (live window, game noise) | 5-minute window of a live BGMI stream | — | 81 s (about 3.7× real time) |
| Whole run | 6-minute gameplay file with chat replay | Anthropic (Claude) | 2 min 18 s |
| Whole run | 6-minute gameplay file with chat replay | Free local AI (Ollama, gemma3:4b) | 3 min 01 s |
| Whole run, find a moment | 3-minute podcast file | Anthropic (Claude) | 1 min 25 s |
| Re-run with a new "find a moment" | 2-minute podcast (download, transcript and signals cached) | none | 11.5 s |
| Caption a whole video (`buckclips caption`) | 35-second clip | none | 19 s |
| Re-render one hand-edited clip | 12-second short | — | 10 s |
| Live clipping | 12 minutes of a YouTube live stream | none | 6 clips during the stream; best-of pass after it in 3 min 19 s |
| Docker (CPU, faster-whisper) | 34-second clip, first run (includes the speech model download) | none | 8 min 21 s |
| Docker: transcription on the CPU (4 cores) | 3 minutes of BGMI game audio | — | 1 min 58 s with the new defaults (int8, no retries); 21 min 20 s in 0.1.0 (float32 with retries) |

Downloads: YouTube serves a whole low-resolution file at full speed (a 106-minute episode's audio in 34 s), so clipping part of a long video downloads the whole low-res audio and video and cuts the part on your machine.

## AI cost

| Run | Models | Cost |
|---|---|---|
| 6-minute gameplay, ranking + frame check + titles | Anthropic defaults (Claude Haiku for scoring, Sonnet for ranking and vision) | $0.031 |
| 3-minute podcast, find a moment + ranking + titles | same | $0.029 |
| Any run | Free local AI (Ollama, LM Studio) | $0.00 |
| Any run | No AI key (clips from audio, video and chat signals) | $0.00 |

**Worst case for an hour of video** with the default models, from buckclips' own estimate (`detect.rank.estimate_per_hour`): about **$0.21**, of which $0.15 is the vision check of the top candidates. Turn vision off (`detect.rank.vision = false`) to bring it to about $0.06. Every run has a spend cap ($1.00 by default) and shows an estimate before spending.

## How to measure on your machine

```bash
uv run buckclips doctor                        # what buckclips will use (encoder, transcription)
time uv run buckclips run <link or file> -y    # the whole pipeline; per-step times are in
                                               # buckclips-projects/<project>/manifest.json
```

Corrections and numbers from other machines (an NVIDIA PC, an Intel Mac, Linux) are welcome as a pull request.
