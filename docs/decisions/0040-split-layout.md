# 0040. Split layout: two people in two stacked bands

- Status: accepted
- Date: 2026-12-18
- Related: 0025 (facecam layouts), 0037 (speaker tracking)

## Context

Speaker tracking (0037) shows one person at a time. On a single-camera podcast or a video call with both people side by side, a common short instead shows both at once, one above the other, so their reactions are seen too.

## Decision

- New layout kind `split` with `people`: two boxes in source fractions, top band first. The renderer splits the frame, cuts each box to the band's shape (half the output's height, 9:8 for a 9:16 short) and stacks the two. Captions sit on the seam between them.
- The two people are found with the speaker tracker's face tracks (`speakers.two_people`):
  - Two tracks must each be on screen for at least 60 % of the clip, together for at least 60 % of it, and at least 15 % of the frame width apart. The left person goes on top.
  - Each box is about three face heights tall, the face 42 % down, at the band's shape, kept inside the frame.
- It's opt-in:
  - `render.short_layout = "split"`;
  - the clip editor's **Two speakers** card (`layout: "split"` on `PUT …/plans/{id}` finds the people for that clip);
  - `follow: "split"` on the MCP tool `edit_clip`.
- When two people aren't on screen together, the clip follows the speaker instead, with a note. The editor says so, and the clip keeps its layout.

## Consequences

- An edited multi-camera podcast mostly gets the speaker crop: its close-ups show one person at a time. Tested on a two-camera podcast, the wide shot was split cleanly (host on top, guest below) and every close-up shot was turned down.
- The boxes are fixed for the clip. People who move around a lot could leave their band; following each face is possible later with the same tracks.
