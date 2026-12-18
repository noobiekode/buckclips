"""Run a live session: recorder, chat and clipper together (ADR 0027).

Front-ends (the CLI, the server) only display what this reports and pass on the
user's actions (stop, "clip that!"); the orchestration lives here once (AGENTS.md
rule 2).

Typical use::

    run = LiveRun(settings, tools, LiveOptions(source=url), on_status=..., on_clip=...)
    ws = run.prepare()          # finds the stream, creates the session folder
    run.start()                 # chat, clipper and recorder threads
    run.request_clip(60)        # any time: "clip that!"
    run.wait()                  # until the stream ends (or stop() from elsewhere)
    run.end_recording()         # the clipper starts reviewing the last stretch
    session = run.finish()      # waits for that review, returns the summary
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from buckclips.config import Settings
from buckclips.live.clipper import LiveClipper
from buckclips.live.recorder import Recorder, rtmp_url
from buckclips.live.resolve import LiveStream, resolve_live
from buckclips.live.session import open_session
from buckclips.media import FFmpegTools
from buckclips.models import LiveClip, LiveSession
from buckclips.pipeline import Workspace, write_model

StatusFn = Callable[[LiveSession], None]
ClipFn = Callable[[LiveClip], None]
MessageFn = Callable[[str, str], None]  # (level: "info"|"warning", text)


@dataclass(frozen=True)
class LiveOptions:
    source: str | None = None  # live URL; None with obs=True
    obs: bool = False
    minutes: float | None = None  # stop after this much stream time
    chat: str | None = None  # chat URL to follow (OBS mode, or to override)
    no_chat: bool = False
    no_clips: bool = False
    #: The facecam as fractions ("0.75,0,0.25,0.3") or "none"; None = detect it.
    facecam: str | None = None


class LiveRun:
    """One live session from start to summary.

    Raises:
        IngestError: From :meth:`prepare`, when the URL isn't live or can't be read.
    """

    def __init__(self, settings: Settings, tools: FFmpegTools, options: LiveOptions, *,
                 on_status: StatusFn | None = None, on_clip: ClipFn | None = None,
                 on_message: MessageFn | None = None) -> None:  # fmt: skip
        self.settings, self.tools, self.options = settings, tools, options
        self.on_status = on_status or (lambda s: None)
        self.on_clip = on_clip or (lambda c: None)
        self.say = on_message or (lambda level, text: None)
        self.source = rtmp_url(settings.live.rtmp_port) if options.obs else str(options.source)
        self.found: LiveStream | None = None
        self.ws: Workspace | None = None
        self.clipper: LiveClipper | None = None
        self.session: LiveSession | None = None
        self._stop = threading.Event()  # ends the recording (and chat)
        self._done = threading.Event()  # recording finished: clipper drains
        self._abort = threading.Event()  # skip the final review
        self._threads: dict[str, threading.Thread] = {}
        self._chat: tuple = ()  # type: ignore[type-arg]

    def prepare(self) -> Workspace:
        """Find the stream (URL mode) and create the session folder."""
        label = "obs"
        if not self.options.obs:
            # Before creating anything: a bad link fails with no empty folder, and the
            # folder is named after the channel rather than a video id.
            self.found = resolve_live(self.source, self.settings)
            label = self.found.channel or "stream"
        # Local time in the folder name: it's for people.
        self.ws = open_session(self.source, self.settings, datetime.now().astimezone(), label)
        return self.ws

    def start(self) -> None:
        """Start chat, the clipper and the recorder (all in background threads)."""
        assert self.ws is not None, "call prepare() first"
        ws, opts = self.ws, self.options
        page = self.found.page_url if self.found else None
        chat_url = opts.chat or (None if opts.obs else page or self.source)
        if chat_url and not opts.no_chat:
            from buckclips.live.chat import start_chat

            started = start_chat(ws, self.settings, chat_url,
                                 self.found.platform if self.found else "", self._stop,
                                 lambda m: self.say("warning", f"chat: {m}"))  # fmt: skip
            if started is None:
                self.say("info", f"No live chat reader for {chat_url}; recording without chat.")
            else:
                self._chat = started
        if self.settings.live.clip_while_live and not opts.no_clips:
            self.clipper = LiveClipper(
                ws,
                self.settings,
                self.tools,
                on_clip=self.on_clip,
                warn=lambda m: self.say("warning", f"clips: {m}"),
                facecam=opts.facecam,
            )
            self._threads["clips"] = threading.Thread(
                target=self.clipper.run, args=(self._done, self._abort), name="live-clips",
                daemon=True)  # fmt: skip
            self._threads["clips"].start()

        def on_event(kind: str, s: LiveSession) -> None:
            if kind.startswith("warning:"):
                self.say("warning", kind.split(":", 1)[1])
            if self._chat:
                s.chat_messages = self._chat[0].count
            self.on_status(s)

        recorder = Recorder(ws, self.settings, self.source, "rtmp" if opts.obs else "url",
                            self.tools, on_event=on_event,
                            max_duration_s=opts.minutes * 60 if opts.minutes else None)  # fmt: skip

        def record() -> None:
            self.session = recorder.run(self._stop)

        self._threads["record"] = threading.Thread(target=record, name="live-record",
                                                   daemon=True)  # fmt: skip
        self._threads["record"].start()

    @property
    def recording(self) -> bool:
        t = self._threads.get("record")
        return t is not None and t.is_alive()

    def request_clip(self, seconds: float | None = None) -> bool:
        """'Clip that!' Returns False when clips aren't being made in this session."""
        if self.clipper is None:
            return False
        self.clipper.request_clip(seconds or self.settings.live.manual_clip_s)
        return True

    def stop(self) -> None:
        """End the recording (the current segment is finished first)."""
        self._stop.set()

    def abort_review(self) -> None:
        """Skip reviewing the last stretch for clips (when finishing)."""
        self._abort.set()

    def wait(self, timeout: float | None = None) -> bool:
        """Block until the recording ends; True if it has."""
        t = self._threads.get("record")
        if t is not None:
            t.join(timeout)
        return not self.recording

    def end_recording(self) -> None:
        """Stop recording and chat, and let the clipper start its final review.

        Returns at once; watch :meth:`reviewing` and call :meth:`abort_review` to skip
        the review, then :meth:`finish`.
        """
        self._stop.set()
        self._done.set()
        if self._chat:
            self._chat[1].join(10)
        self.wait(30)

    def finish(self) -> LiveSession | None:
        """Wait for the clipper, save the final session state and return it."""
        self.end_recording()
        clips = self._threads.get("clips")
        if clips is not None:
            clips.join()
        s = self.session
        if s is not None and self.ws is not None and self._chat:
            s.chat_messages = self._chat[0].count
            write_model(self.ws.path("live/session.json"), s)
        return s

    def reviewing(self) -> bool:
        """Whether the clipper is still working after the recording ended."""
        t = self._threads.get("clips")
        return t is not None and t.is_alive()
