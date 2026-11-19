# 0015. Generate synthetic test media; never commit third-party footage

- Status: accepted
- Date: 2026-11-19
- Answers: Open Question Q11

## Context

End-to-end tests need video with known "highlights". Real stream footage is copyrighted and large.

## Decision

- `buckclips.testing.synth` generates, with FFmpeg lavfi, a **synthetic "gameplay stream"**:
  - moving test-pattern "gameplay";
  - a static corner "facecam" box with a bordered rectangle and a drawn face-like shape;
  - quiet background audio with **loud bursts and fast motion at known timestamps**;
  - a matching synthetic chat log with message spikes after the bursts.
- Unit tests use small numpy arrays. E2E tests generate the sample into a temp directory, which takes a few seconds and is cached per test session.
- A real-footage smoke test runs only when `BUCKCLIPS_E2E_SAMPLE=/path/to/clip.mp4` is set; that media is never committed.
- Transcription in CI uses a stub backend unless the `slow` marker is enabled. The synthetic sample uses macOS `say` or `espeak` speech when available.

## Alternatives considered

- **Committing a Creative Commons gameplay clip.** Licence bookkeeping, repo bloat, and still not enough for repeatable ground truth.

## Consequences

- The detection tests assert that the known burst timestamps are found, which is an objective check.
