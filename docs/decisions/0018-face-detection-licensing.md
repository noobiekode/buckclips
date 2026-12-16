# 0018. Detect faces with OpenCV YuNet, not YOLO/ultralytics

- Status: accepted, amended by [0025](0025-facecam-layouts.md) (model bundled, not downloaded)
- Date: 2026-11-19

## Context

Facecam detection needs a face detector. A common choice, `ultralytics` YOLO, is AGPL-3.0 and incompatible with our MIT plus commercial-hosting plan (ADR 0006).

## Decision

- Use **OpenCV's `FaceDetectorYN` (YuNet)**:
  - the ONNX model is MIT-licensed (OpenCV Zoo), about 230 KB;
  - it is downloaded on first use to the cache directory and verified by SHA-256;
  - it runs on CPU fast enough at 480p proxy resolution.
- Facecam detection combines three cues:
  - face stability;
  - rectangle-border evidence;
  - a corner prior.
- Detection runs once per source and is cached. A manual override always wins.
- The detector sits behind the `FaceDetector` protocol, so MediaPipe (Apache-2.0) or Apple Vision can be added as plugins.

## Alternatives considered

- **ultralytics YOLO.** AGPL.
- **MediaPipe as the default.** Apache-2.0 and good, but a heavier install with spottier wheel coverage on new Python versions. Kept as an option.

## Consequences

- `opencv-python-headless` (Apache-2.0) is in the `faces` extra, which the quickstart installs by default.
