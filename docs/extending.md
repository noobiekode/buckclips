# Extending buckclips

Extension points are discovered through Python entry points ([ADR 0010](decisions/0010-job-queue-and-plugin-entry-points.md)), so you can ship an extension as a separate package without forking. Guides are added as each extension point lands.

- [Add a pipeline stage](#add-a-pipeline-stage)
- [Add a download source](#add-a-download-source)
- [Add a chat source plugin](#add-a-chat-source-plugin)
- [Add a signal to the highlight scorer](#add-a-signal-to-the-highlight-scorer)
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

## Add a download source

buckclips downloads through [yt-dlp](https://github.com/yt-dlp/yt-dlp), which already supports 1000+ sites. If a site isn't supported:

1. **Best:** add an extractor to yt-dlp upstream, so everyone benefits.
2. **Local or private sites:** write a [yt-dlp extractor plugin](https://github.com/yt-dlp/yt-dlp#plugins). This is a package with a `yt_dlp_plugins/extractor/` namespace module. Install it into the same environment (`uv pip install ./my-plugin`); yt-dlp loads it automatically and buckclips needs no changes.
3. **Not a website at all** (for example a capture card or a NAS): export a file and pass its path. Local files are first-class inputs.

## Add a chat source plugin

Chat fetchers implement the `ChatSource` protocol and are registered as an entry point ([ADR 0008](decisions/0008-chat-sources.md)):

```python
# my_chat_plugin/__init__.py
from pathlib import Path

from buckclips.config import Settings
from buckclips.ingest.chat import author_id
from buckclips.models import ChatMessage, SourceInfo


class MyPlatformChat:
    name = "myplatform"
    experimental = True  # True if it relies on undocumented endpoints

    def supports(self, source: SourceInfo) -> bool:
        return source.platform == "MyPlatform"

    def fetch(self, source: SourceInfo, settings: Settings, workdir: Path) -> list[ChatMessage]:
        rows = ...  # call the platform
        return [
            ChatMessage(t=r["offset"], author=author_id(r["user"]), text=r["text"]) for r in rows
        ]
```

```toml
# my_chat_plugin/pyproject.toml
[project.entry-points."buckclips.chat_sources"]
myplatform = "my_chat_plugin:MyPlatformChat"
```

**Rules:**

- Mark anything that uses undocumented or unofficial endpoints `experimental = True`. It then only runs when the user sets `chat.experimental_fetchers = true`.
- Raise freely: the pipeline catches every plugin exception and continues without chat.
- Hash author names with `author_id()`. buckclips never stores chatter names.

## Add a signal to the highlight scorer

A signal measures one thing over time. Implement the `Signal` protocol:

```python
import numpy as np

from buckclips.models.signals import SignalSeries
from buckclips.signals import SignalInputs, series, unavailable


class KillFeedSignal:
    """Counts kill-feed entries detected by OCR (example)."""

    names = ("video.killfeed",)

    def compute(self, inputs: SignalInputs) -> list[SignalSeries]:
        if inputs.media.proxy is None:
            return [unavailable("video.killfeed", inputs.hop_s, "no video")]
        values = np.zeros(inputs.n_bins)
        for t in detect_kills(inputs.workspace.path(inputs.media.proxy)):  # your code
            values[inputs.bin_of(t)] += 1
        return [series("video.killfeed", values, inputs.hop_s, unit="kills")]
```

Register it from your package:

```toml
[project.entry-points."buckclips.signals"]
killfeed = "my_package:KillFeedSignal"
```

Then give it a weight in the scorer config (see [highlight-detection.md](highlight-detection.md)). A signal without a weight is computed and plotted, but doesn't affect scores.

**Rules:**

- Return raw, interpretable values. Don't normalise; `detect` does that robustly per stream.
- Return `unavailable(...)` rather than zeros when you have no data. Zeros would be read as "nothing happened" and drag scores down.
- Set `penalty=True` for signals where high means less interesting.
- Read inputs only through `SignalInputs`. If you need a new artifact, add it to the `SIGNALS` stage inputs so caching stays correct.
