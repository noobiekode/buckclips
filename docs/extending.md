# Extending buckclips

Extension points are discovered through Python entry points ([ADR 0010](decisions/0010-job-queue-and-plugin-entry-points.md)), so you can ship an extension as a separate package without forking. Guides are added as each extension point lands.

- [Add a pipeline stage](#add-a-pipeline-stage)
- Add a download source (A2)
- Add a chat source plugin (A2 / A11)
- Add a signal to the highlight scorer (A4)
- Add a layout (A9)
- Add a caption style (A8)

## Add a pipeline stage

A stage is a `Stage` description plus a `run(ctx)` function ([ADR 0003](decisions/0003-artifact-pipeline-and-workspace.md)). The runner handles caching, progress, failures and the manifest; your function only reads and writes artifacts.

**1. Define the output model** in `core/buckclips/models/`:

```python
from buckclips.models import Artifact


class WordCount(Artifact):
    """``word_count.json``: number of transcript words per minute."""

    per_minute: list[int]
```

**2. Write the stage:**

```python
from buckclips.pipeline import Stage, StageContext, read_model, write_model


def _run(ctx: StageContext) -> None:
    transcript = read_model(ctx.workspace.path("transcript.json"), Transcript)
    counts = ...  # your logic
    ctx.progress(0.5, "counting")  # optional progress
    if not counts:
        ctx.warn("transcript is empty")  # non-fatal, shown to the user
    write_model(ctx.workspace.path("word_count.json"), WordCount.new(per_minute=counts))


WORD_COUNT = Stage(
    name="word_count",
    run=_run,
    inputs=("transcript.json",),  # changes here invalidate the cache
    outputs=("word_count.json",),  # must all exist after run()
    config_sections=("transcribe",),  # settings sections that affect the output
    version=1,  # bump when the logic changes
)
```

**3. Register it** in the stage list used by `run_pipeline` (the default list is assembled in `buckclips.pipeline.stages` once the built-in stages exist).

**4. Test it** with a temporary workspace:

```python
def test_word_count(tmp_path, settings):
    ws = Workspace.open_or_create(tmp_path / "p")
    write_model(ws.path("transcript.json"), make_transcript(...))
    run_pipeline(ws, settings, [WORD_COUNT])
    assert read_model(ws.path("word_count.json"), WordCount).per_minute == [...]
```

**Rules:**

- Never read files you didn't declare in `inputs`; otherwise caching becomes wrong.
- Write only via `write_model` / `write_json_atomic`, which are atomic.
- Raise on real failure. Use `ctx.warn` for optional inputs that are missing, and `ctx.mark_partial(reason)` when you degrade (e.g. the LLM budget was reached).
