"""Live-stream clipping (ADR 0027). L1: recording a live stream into segments.

Public interface::

    from buckclips.live import Recorder, resolve_live, rtmp_url, open_session
"""

from buckclips.live.recorder import Recorder, rtmp_url
from buckclips.live.resolve import LiveStream, resolve_live
from buckclips.live.session import open_session

__all__ = ["LiveStream", "Recorder", "open_session", "resolve_live", "rtmp_url"]
