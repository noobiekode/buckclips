"""Highlight signals: one raw time series per cue (ADR 0003, analysis §3.2).

Public interface::

    from buckclips.signals import SIGNALS, Signal, SignalInputs, series, unavailable
"""

from buckclips.signals.base import Signal, SignalInputs, series, unavailable
from buckclips.signals.stage import SIGNALS, builtin_signals

__all__ = ["SIGNALS", "Signal", "SignalInputs", "builtin_signals", "series", "unavailable"]
