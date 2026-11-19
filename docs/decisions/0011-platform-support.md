# 0011. Support macOS Apple Silicon first, Linux second and Windows on a best-effort basis

- Status: accepted
- Date: 2026-11-19
- Answers: Open Question Q7

## Context

The first priority is "clone, add keys, clip on your laptop". The product owner develops on Apple Silicon, and many streamers use Windows. Our time is limited.

## Decision

| Platform | Tier | Meaning |
|---|---|---|
| macOS 14+, Apple Silicon | **Tier 1** | CI-tested; mlx-whisper and VideoToolbox are first-class; the quickstart is verified here |
| Linux x86_64 (CPU or NVIDIA CUDA) | **Tier 1** | CI-tested; faster-whisper, plus NVENC where present |
| Windows 10/11 | **Best effort** | Pure-Python paths should work; not CI-tested in v0.1; bug reports welcome; WSL2 documented as the recommended route |
| macOS Intel | Best effort | CPU paths only |

- CI runs on `ubuntu-latest` and `macos-latest` (arm64).
- Code avoids POSIX-only APIs where a portable one exists (`pathlib`, `subprocess` without a shell), so Windows can be promoted later.

## Alternatives considered

- **Windows Tier 1 now.** Doubles the test matrix and needs native-path and encoder testing we can't do yet.

## Consequences

- The docs carry a support table.
- A Windows CI job will be added once a maintainer can triage Windows issues.
