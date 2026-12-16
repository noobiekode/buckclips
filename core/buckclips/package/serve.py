"""A tiny local file server for ``gallery.html`` (``buckclips gallery --serve``).

Browsers need HTTP range requests to seek in a video, which Python's built-in
``http.server`` doesn't answer; some also refuse to play videos from a ``file://``
page. This serves one project folder on 127.0.0.1 only, read-only, with ranges.
The full local server and UI come with Phase B (ADR 0014).
"""

from __future__ import annotations

import http.server
import os
import re
import socketserver
from functools import partial
from pathlib import Path

_RANGE = re.compile(r"bytes=(\d*)-(\d*)$")


class _Handler(http.server.SimpleHTTPRequestHandler):
    _remaining: int | None = None  # bytes left of the current range response

    def log_message(self, format: str, *args: object) -> None:
        pass  # quiet: the CLI prints the address once

    def send_head(self):  # type: ignore[no-untyped-def]
        path = Path(self.translate_path(self.path))
        header = self.headers.get("Range")
        if not header or not path.is_file():
            return super().send_head()
        match = _RANGE.match(header.strip())
        size = path.stat().st_size
        if not match or size == 0:
            self.send_error(416)
            return None
        first, last = match.groups()
        if first == "":  # suffix range: the last N bytes
            start, end = max(0, size - int(last or 0)), size - 1
        else:
            start, end = int(first), min(int(last) if last else size - 1, size - 1)
        if start > end or start >= size:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.end_headers()
            return None
        f = path.open("rb")
        f.seek(start)
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(str(path)))
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        self._remaining = end - start + 1
        return f

    def copyfile(self, source, outputfile):  # type: ignore[no-untyped-def]
        remaining = getattr(self, "_remaining", None)
        if remaining is None:
            return super().copyfile(source, outputfile)
        while remaining > 0:
            chunk = source.read(min(256 * 1024, remaining))
            if not chunk:
                break
            outputfile.write(chunk)
            remaining -= len(chunk)
        self._remaining = None
        return None

    def end_headers(self) -> None:
        self.send_header("Accept-Ranges", "bytes")
        super().end_headers()


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request: object, client_address: object) -> None:
        # Browsers routinely abandon video downloads (seeking, scrolling, switching to
        # range requests); that's a closed connection, not a server error.
        import sys

        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            return
        super().handle_error(request, client_address)  # type: ignore[arg-type]


def make_server(root: Path, port: int = 0) -> _Server:
    """A server for ``root`` on 127.0.0.1 (``port`` 0 = any free port)."""
    handler = partial(_Handler, directory=os.fspath(root))
    return _Server(("127.0.0.1", port), handler)
