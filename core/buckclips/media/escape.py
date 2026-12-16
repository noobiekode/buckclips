"""Escaping for values embedded in FFmpeg filtergraphs.

A filtergraph string is parsed twice: first into filters (where ``[ ] , ;`` and
quotes are special), then each filter's ``key=value`` list (where ``:`` separates
options and ``\\`` / ``'`` escape). A Windows path like ``C:\\clips\\it's.ass``
breaks both levels unless escaped for each, in this order.
"""

from __future__ import annotations

_LEVEL1 = ("\\", "'", ":")  # option-value level (backslash must be first)
_LEVEL2 = ("\\", "'", "[", "]", ",", ";")  # filtergraph level


def escape_filter_value(value: str) -> str:
    """Escape ``value`` for use as an option value inside a filtergraph string.

    Example:
        ``f"subtitles=filename={escape_filter_value(str(ass_path))}"``
    """
    for ch in _LEVEL1:
        value = value.replace(ch, "\\" + ch)
    for ch in _LEVEL2:
        value = value.replace(ch, "\\" + ch)
    return value
