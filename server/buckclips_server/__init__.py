"""buckclips local server: a versioned JSON API, a job queue and the web UI.

Start it with ``buckclips serve``. See ADR 0028 and ``server/README.md``.
"""

from buckclips_server.app import create_app

__all__ = ["create_app"]
