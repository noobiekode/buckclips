"""Runs Autopilot's schedule in the local server (ADR 0030).

A background thread wakes every :data:`TICK_S` seconds and checks each watch that
is due. Checks only list a channel (metadata, a few entries); the clipping itself
is an ordinary run job, queued through the same validation as ``POST /runs``.
Watches with ``live`` on are also asked every few minutes whether the channel is
live; a new stream starts an ordinary live session job.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from buckclips.autopilot import (
    ListFn,
    LiveFn,
    LiveStartFn,
    QueueFn,
    Watch,
    WatchStore,
    check,
    check_live,
    list_channel,
    live_now,
)
from buckclips.config import Settings

log = logging.getLogger(__name__)

TICK_S = 30.0


class AutopilotScheduler:
    """Checks due watches in a daemon thread; ``check_now`` runs one on demand."""

    def __init__(
        self,
        store: WatchStore,
        settings: Callable[[], Settings],
        queue: QueueFn,
        list_fn: ListFn = list_channel,
        tick_s: float = TICK_S,
        start_live: LiveStartFn | None = None,
        live_fn: LiveFn = live_now,
    ) -> None:
        self.store = store
        self._settings = settings
        self._queue = queue
        self._list = list_fn
        self._start_live = start_live
        self._live = live_fn
        self._tick = tick_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._busy: set[tuple[str, str]] = set()
        self._busy_lock = threading.Lock()

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="autopilot", daemon=True)
        self._thread.start()

    def shutdown(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def check_now(self, owner: str, watch_id: str) -> Watch | None:
        """Check one watch now (skipped, returning it as is, if a check is running)."""
        key = (owner, watch_id)
        with self._busy_lock:
            if key in self._busy:
                return self.store.get(owner, watch_id)
            self._busy.add(key)
        try:
            watch = check(self.store, owner, watch_id, self._settings(), self._queue, self._list)
            if watch is not None and watch.live:
                watch = self._check_live(owner, watch_id) or watch
            return watch
        finally:
            with self._busy_lock:
                self._busy.discard(key)

    @property
    def live_enabled(self) -> bool:
        """Whether watches can start live sessions here."""
        return self._start_live is not None

    def _check_live(self, owner: str, watch_id: str) -> Watch | None:
        if self._start_live is None:
            return None
        return check_live(self.store, owner, watch_id, self._settings(), self._start_live,
                          self._live)  # fmt: skip

    def run_due(self) -> int:
        """Check every due watch once; returns how many were checked."""
        checked = 0
        for watch in self.store.list():
            if self._stop.is_set():
                break
            if watch.due():
                self.check_now(watch.owner, watch.id)  # includes the live check
                checked += 1
            elif watch.live_due():
                key = (watch.owner, watch.id)
                with self._busy_lock:
                    if key in self._busy:
                        continue
                    self._busy.add(key)
                try:
                    self._check_live(watch.owner, watch.id)
                finally:
                    with self._busy_lock:
                        self._busy.discard(key)
                checked += 1
        return checked

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_due()
            except Exception:  # never let one bad check end the schedule
                log.exception("autopilot check failed")
            self._stop.wait(self._tick)
