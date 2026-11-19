"""Chat source plugins (ADR 0008).

Built-in sources are the chat file import and YouTube via yt-dlp. Anything that
relies on undocumented platform endpoints (Twitch GraphQL, Kick) is an
**experimental plugin** registered under the ``buckclips.chat_sources`` entry-point
group and loaded only when ``chat.experimental_fetchers`` is true. Every plugin call
is isolated: an exception becomes a warning and "no chat", never a failed run.
"""

from __future__ import annotations

import logging
from importlib.metadata import entry_points
from pathlib import Path
from typing import Protocol, runtime_checkable

from buckclips.config import Settings
from buckclips.models import ChatMessage, SourceInfo

log = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "buckclips.chat_sources"


@runtime_checkable
class ChatSource(Protocol):
    """A way to fetch chat replay for a source."""

    name: str
    experimental: bool

    def supports(self, source: SourceInfo) -> bool:
        """Whether this source can fetch chat for ``source``."""
        ...

    def fetch(self, source: SourceInfo, settings: Settings, workdir: Path) -> list[ChatMessage]:
        """Fetch chat. May raise; callers isolate failures."""
        ...


class YouTubeChatSource:
    """YouTube chat replay through yt-dlp's documented ``live_chat`` subtitle track."""

    name = "youtube"
    experimental = False

    def supports(self, source: SourceInfo) -> bool:
        return source.platform.lower().startswith("youtube") and source.has_live_chat

    def fetch(self, source: SourceInfo, settings: Settings, workdir: Path) -> list[ChatMessage]:
        from buckclips.ingest.chat.parsers import parse_chat_file
        from buckclips.ingest.ytdlp import download_live_chat

        path = download_live_chat(source.input, settings, workdir / "chat_download.%(ext)s")
        if path is None:
            return []
        _, messages = parse_chat_file(path)
        return messages


def load_plugins(settings: Settings) -> list[ChatSource]:
    """Built-in sources plus entry-point plugins (experimental ones only if enabled)."""
    sources: list[ChatSource] = [YouTubeChatSource()]
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        try:
            obj = ep.load()
            plugin = obj() if isinstance(obj, type) else obj
        except Exception as exc:  # a broken plugin must not break the pipeline
            log.warning("chat source plugin %s failed to load: %s", ep.name, exc)
            continue
        if not isinstance(plugin, ChatSource):
            log.warning("chat source plugin %s does not implement ChatSource", ep.name)
            continue
        if plugin.experimental and not settings.chat.experimental_fetchers:
            continue
        sources.append(plugin)
    return sources
