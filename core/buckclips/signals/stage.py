"""The ``signals`` stage: compute every enabled signal into ``signals/*.json``."""

from __future__ import annotations

import logging
from importlib.metadata import entry_points

from buckclips.models.signals import SignalIndex, SignalSeries
from buckclips.pipeline import Stage, StageContext, write_model
from buckclips.signals.audio import AudioSignals
from buckclips.signals.base import Signal, SignalInputs, unavailable
from buckclips.signals.text import ChatSignals, HeatmapSignal, TranscriptCues
from buckclips.signals.video import VideoSignals

log = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "buckclips.signals"
INDEX_JSON = "signals/index.json"


def builtin_signals() -> list[Signal]:
    return [AudioSignals(), VideoSignals(), TranscriptCues(), ChatSignals(), HeatmapSignal()]


def plugin_signals() -> list[Signal]:
    found: list[Signal] = []
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        try:
            obj = ep.load()
            plugin = obj() if isinstance(obj, type) else obj
        except Exception as exc:
            log.warning("signal plugin %s failed to load: %s", ep.name, exc)
            continue
        if isinstance(plugin, Signal):
            found.append(plugin)
        else:
            log.warning("signal plugin %s does not implement Signal", ep.name)
    return found


def _run(ctx: StageContext) -> None:
    cfg = ctx.settings.signals
    inputs = SignalInputs(workspace=ctx.workspace, settings=ctx.settings, hop_s=cfg.hop_s)
    signals = [s for s in [*builtin_signals(), *plugin_signals()]
               if not set(s.names) <= set(cfg.disabled)]  # fmt: skip
    produced: dict[str, bool] = {}
    for i, signal in enumerate(signals):
        ctx.progress(i / len(signals), f"computing {', '.join(signal.names)}")
        try:
            results = signal.compute(inputs)
        except Exception as exc:
            # One broken signal (e.g. an odd codec in the proxy) must not sink the
            # whole run: its weight is redistributed during fusion.
            ctx.warn(f"signal {', '.join(signal.names)} failed: {exc}")
            results = [unavailable(n, cfg.hop_s, f"failed: {exc}") for n in signal.names]
        for result in results:
            if result.name in cfg.disabled:
                result = SignalSeries.new(
                    name=result.name, available=False, hop_s=cfg.hop_s, note="disabled in config"
                )
            write_model(ctx.workspace.path(f"signals/{result.name}.json"), result)
            produced[result.name] = result.available
    write_model(
        ctx.workspace.path(INDEX_JSON),
        SignalIndex.new(hop_s=cfg.hop_s, duration=inputs.duration, signals=produced),
    )


SIGNALS = Stage(
    name="signals",
    run=_run,
    inputs=("source.json", "media.json", "media/audio.wav", "transcript.json", "chat.json"),
    outputs=(INDEX_JSON,),
    config_sections=("signals",),
    version=2,  # 2: audio.voice records its speech gate (``active``)
)
