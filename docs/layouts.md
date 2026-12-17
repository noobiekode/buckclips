# Layouts

How each clip turns the 16:9 video into the output frame. Design: [ADR 0023](decisions/0023-render-v1.md) (crop), [ADR 0025](decisions/0025-facecam-layouts.md) (facecam) and [ADR 0037](decisions/0037-speaker-tracking.md) (speaker tracking).

| Layout | Used for | What it looks like |
|---|---|---|
| `stacked` | Shorts, when the stream has a facecam (default) | Facecam on top (35 % of the height), gameplay below, captions on the seam. `cam_position = "bottom"` puts the cam under the gameplay |
| `inset` | Shorts, if you prefer (`render.short_layout = "inset"`) | Full-height gameplay with the facecam overlaid near the top: centred, or in the top-left or top-right corner (`cam_position`), as a rectangle or a circle (`cam_shape`) |
| `blur` | Shorts, if you prefer (`render.short_layout = "blur"`) | The whole frame, nothing cut off, over a blurred and zoomed copy of itself instead of black bars. Good for games whose HUD matters |
| `crop` | Shorts without a facecam, or clips where the cam isn't visible | A full-height 9:16 window that follows whoever is talking (podcasts, interviews) or the action (gameplay) |
| `split` | Shorts of two people on screen together, if you choose it (`render.short_layout = "split"`) | Each person in their own band, one above the other, captions between them. For single-camera podcasts and video calls |
| `fit` | Long 16:9 clips | The whole frame, letterboxed if needed |

## Podcasts and interviews: following the speaker

When a clip shows people on camera (a podcast, an interview, a "just chatting" stream), the 9:16 window frames the person talking and cuts to the other person when they answer. It works with one fixed camera and with edited multi-camera videos:

- **Camera cuts.** Each camera shot is framed on its own, and the crop changes on the exact frame the video cuts. Dissolves count as cuts too.
- **Who talks.** buckclips watches each face's mouth, with the head's own movement taken out, during the words of the transcript. A listener laughing or nodding between sentences doesn't take the shot.
- **Calm cuts.** A new speaker has to lead clearly for a moment, and every shot lasts at least 1.5 seconds, so short replies ("yeah", "right") don't make the picture jump.
- **Together when they fit.** When everyone fits inside the 9:16 window at once, it frames them together and doesn't cut.

This is `render.short_crop = "auto"` (the default): it follows the speaker when someone is on camera for most of the clip, and the action otherwise. `"speaker"` always tries the speaker first. To change one clip, open its editor and pick **Follow speaker** or **Follow action** under **Style**.

### Two people at once: the split

For a podcast or a call filmed with both people in one shot, pick **Two speakers** in a clip's editor, or set `render.short_layout = "split"` for every short. Each person gets half of the frame, cut around their face and shoulders, the person on the left on top, with captions on the line between them.

It needs both people on screen together for most of the clip. An edited multi-camera video that cuts between close-ups doesn't qualify, so those clips follow whoever is talking instead (and the editor says why).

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

Every clip is checked: when the streamer switches to a scene without the cam overlay (a "just chatting" scene, a cutscene), that clip uses the plain crop. A camera picture that fills the whole frame height (a podcast close-up) is never taken for a facecam overlay.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `render.short_layout` | `auto` | `auto` (stacked when a facecam is found), `stacked`, `inset`, `crop`, `blur`, `split` |
| `render.cam_share` | 0.35 | Stacked: share of the height for the facecam |
| `render.cam_position` | `top` | `top` or `bottom` (stacked); `top`, `top_left` or `top_right` (inset). A position a layout can't use falls back to `top` |
| `render.cam_shape` | `rect` | Inset cam: `rect` or `circle` |
| `render.short_crop` | `auto` | `auto` follows the speaker when people are on camera and the action otherwise; `speaker`; `motion` follows the action; `center` stays in the middle |
| `render.crop_dead_zone`, `render.crop_max_speed` | 0.10, 0.25 | How calmly the crop follows the action |

## Editing a clip's layout

In the app, open a clip's editor and pick a layout under **Style**: cam on top or at the bottom, a cam inset (centred, top left, top right or round), follow the speaker, two speakers (split), follow the action, blurred fill, or the whole frame. Picking **Follow speaker** tracks that clip again, which takes a few seconds.

Each plan (`plans/<id>.json`) has a `layout` with `kind`, the `crop_track` (centre over time; two keys at the same time are a hard cut), the `facecam` part shown, `cam_share`, `cam_position` and `cam_shape`. Change them and run `buckclips render <project>`. The cam is cut to the shape its spot needs (a square for a round cam), never stretched.
