# Layouts

How each clip turns the 16:9 stream into the output frame. Design: [ADR 0023](decisions/0023-render-v1.md) (crop) and [ADR 0025](decisions/0025-facecam-layouts.md) (facecam).

| Layout | Used for | What it looks like |
|---|---|---|
| `stacked` | Shorts, when the stream has a facecam (default) | Facecam on top (35 % of the height), gameplay below, captions on the seam |
| `inset` | Shorts, if you prefer (`render.short_layout = "inset"`) | Full-height gameplay with the facecam overlaid near the top |
| `crop` | Shorts without a facecam, or clips where the cam isn't visible | A full-height 9:16 window that follows the action |
| `fit` | Long 16:9 clips | The whole frame, letterboxed if needed |

## The facecam

buckclips finds the webcam overlay once per stream and shows what it found in the run summary, with a picture: open `<project>/facecam_debug.jpg`. Faces are outlined in green, the facecam in yellow.

If it's wrong, or missing, set it yourself:

```bash
uv run buckclips run <url> --facecam 0.75,0,0.25,0.3      # x,y,width,height as fractions
uv run buckclips run <url> --facecam 1440,0,480,324       # or in source pixels
uv run buckclips run <url> --facecam none                 # never use facecam layouts
uv run buckclips run <url> --facecam auto                 # back to automatic detection
```

`buckclips render <project> --facecam …` does the same for an existing project and re-plans its clips (hand edits to those plans are replaced).

Every clip is checked: when the streamer switches to a scene without the cam overlay (a "just chatting" scene, a cutscene), that clip uses the plain crop.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `render.short_layout` | `auto` | `auto` (stacked when a facecam is found), `stacked`, `inset`, `crop` |
| `render.cam_share` | 0.35 | Stacked: share of the height for the facecam |
| `render.short_crop` | `motion` | `motion` follows the action; `center` stays in the middle |
| `render.crop_dead_zone`, `render.crop_max_speed` | 0.10, 0.25 | How calmly the crop follows the action |

## Editing a clip's layout

Each plan (`plans/<id>.json`) has a `layout` with `kind`, the gameplay `crop_track` (centre over time), the `facecam` part shown, and `cam_share`. Change them and run `buckclips render <project>`.
