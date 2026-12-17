# 0006. Write all code originally; keep the dependency tree permissive

- Status: accepted
- Date: 2026-11-19

## Context

buckclips is MIT, and a hosted commercial product will be built on it. Every line in the repository has to be ours to license that way, and every runtime dependency has to allow commercial use.

## Decision

1. All buckclips code is written originally in this repository. Code from other projects is never copied in.
2. Runtime dependencies must be permissively licensed (MIT, BSD, Apache-2.0, ISC, PSF, Unlicense, MPL-2.0).
   - **AGPL and GPL Python dependencies are not allowed**; for example, `ultralytics`/YOLO is excluded.
   - FFmpeg is an external binary the user installs, so its build licence is the user's choice.
3. Bundled assets (fonts, models) keep their licence file next to them and are listed in `NOTICE`.
4. CI runs a licence check on the locked dependencies.

## Consequences

- Some things take longer to build.
- `NOTICE` must be updated whenever a bundled asset or notable dependency is added.
