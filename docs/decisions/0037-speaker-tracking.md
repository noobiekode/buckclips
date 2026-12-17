# 0037. Speaker tracking: a 9:16 crop that follows whoever is talking

- Status: accepted
- Date: 2026-12-17
- Related: 0023 (render v1, motion crop), 0025 (facecam layouts)

## Context

buckclips clips podcasts, interviews and "just chatting" streams as well as gameplay. On those, the motion crop drifts towards whoever gestures most, and a centred crop cuts two people in half. A short of a conversation should show the person talking and cut to the other one when they answer.

Most podcasts on YouTube are edited from several cameras: close-ups of each person in different places in the frame, wide shots, and pictures cut in. A tracker that treats a clip as one fixed set frames one spot for the whole clip.

The facecam detector also took a close-up of a podcast guest for a webcam overlay (a box the full height of the frame), and gave the clip the gameplay layout.

## Decision

- New `render/speakers.py`, used by the plan stage and the clip editor:
  1. **Scenes.** One FFmpeg pass decodes the clip at 5 frames a second for analysis and, through a `split`, scores every frame for a scene change (`metadata=print` of `lavfi.scene_score`). A hard cut is a score at least 0.08 and ten times the clip's 95th percentile: dark footage scores real cuts as low as 0.13, below FFmpeg's usual 0.3. A dissolve (a big change between analysed frames, at least 10 grey levels and four times the median, with no hard cut near) is a cut too. Each scene is tracked on its own.
  2. **Faces.** YuNet (already bundled) in every analysed frame, linked into tracks by position. Faces under 8 % of the frame height, inside the facecam overlay, or in under a quarter of a scene's frames don't count.
  3. **Who talks.** Each face is cut out on its box in two frames in a row and scaled to 48 px, so head motion cancels out. Then the change of the mouth area is divided by that of the eye area (about 0.9 talking, 0.4 listening on real footage). Only frames inside transcript words count.
  4. **Shots.** The face with the most smoothed mouth movement gets the shot. A switch needs a 30 % lead held for 0.6 s and a shot of at least 1.5 s. A speaker unseen for a second hands over to someone on screen. People who fit in the window together are framed as a group, with no cuts.
  5. **Keys.** A shot is one crop position. A new shot is two `CropKey`s at the same time, which the renderer now draws as a hard cut: `x_at` takes the value just after a cut, or just before with `before=True`, and `sendcmd_script` never ramps across one.
- `render.short_crop` gains `speaker` and `auto`, and `auto` is the new default. `auto` tracks speakers when a full-frame crop shows a person in at least half the analysed frames, and the motion crop otherwise. With a facecam layout, the gameplay keeps the motion crop. When no one is on camera, `speaker` falls back to the motion crop.
- The clip editor has a **Follow speaker** card. `PUT …/plans/{id}` takes `crop_follow: "speaker" | "action"` and tracks that clip again (`render.plan.retrack`). The MCP tool `edit_clip` takes `follow`.
- The facecam detector rejects a camera region that spans the whole frame height or width: an overlay never does (`not_an_overlay`; detector version `yunet-2023mar-2`).

## Consequences

- Plans for shorts change on the next run, because the plan cache key now includes the tracker version, and hand-edited plans of those projects are replaced. This happens once.
- Planning a short costs one more decode of the clip plus YuNet at 5 fps: about 5 s for a 60 s clip on an M1 Pro.
- The mouth measure is a heuristic. It can misjudge people who move their mouths a lot without speaking, or faces turned away. The 30 % lead and 1.5 s minimum shot keep mistakes from becoming flicker. Audio-visual speaker detection or diarization could replace it later behind the same `speaker_track` interface.
- A picture of a face cut into the video (B-roll) is a face too. When the video cuts to it, it gets the shot, which is usually what an editor would do.
