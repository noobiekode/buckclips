"""Check that an AI agent's MCP connection to this buckclips works (Settings → AI agents → Test).

It connects the way the agent would: for stdio it starts the exact command, arguments
and environment the snippet gives (with the same minimal environment Claude Desktop
and Cursor use), for HTTP it opens the ``/mcp`` URL. Then it does the MCP handshake
and lists the tools. Nothing is clipped or changed.
"""

from __future__ import annotations

import asyncio
import tempfile
import time
from typing import Any, Literal

Transport = Literal["stdio", "http"]

TIMEOUT_S = 45.0  # a cold start imports the whole engine, which is slow the first time


def _last_lines(text: str, n: int = 3) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return " · ".join(lines[-n:])


async def _list_tools(
    transport: Transport, stdio: dict[str, Any], url: str, headers: dict[str, str], errlog: Any
) -> list[str]:
    from mcp import ClientSession, StdioServerParameters

    if transport == "stdio":
        from mcp.client.stdio import stdio_client

        params = StdioServerParameters(
            command=stdio["command"], args=stdio["args"], env=stdio["env"]
        )
        async with (
            stdio_client(params, errlog=errlog) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            return [t.name for t in (await session.list_tools()).tools]

    import httpx2
    from mcp.client.streamable_http import streamable_http_client

    async with (
        httpx2.AsyncClient(headers=headers, timeout=httpx2.Timeout(30.0)) as http,
        streamable_http_client(url, http_client=http) as streams,
        ClientSession(streams[0], streams[1]) as session,
    ):
        await session.initialize()
        return [t.name for t in (await session.list_tools()).tools]


async def check(
    transport: Transport,
    stdio: dict[str, Any],
    url: str,
    timeout: float = TIMEOUT_S,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """``{ok, seconds, tools, error}``: could an agent connect, and which tools would it see.

    ``headers`` go with every HTTP request (the server's launch token, if it has one).
    """
    start = time.monotonic()
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as errlog:
        try:
            tools = await asyncio.wait_for(
                _list_tools(transport, stdio, url, headers or {}, errlog), timeout
            )
        except BaseException as e:
            if isinstance(e, KeyboardInterrupt | SystemExit | asyncio.CancelledError):
                raise
            errlog.seek(0)
            detail = _last_lines(errlog.read())
            if isinstance(e, TimeoutError):
                error = f"No answer in {timeout:.0f} s"
            elif isinstance(e, BaseExceptionGroup):
                error = "; ".join(str(x) or type(x).__name__ for x in e.exceptions)
            else:
                error = str(e) or type(e).__name__
            if detail:
                error = f"{error} ({detail})"
            return {
                "ok": False,
                "seconds": round(time.monotonic() - start, 1),
                "tools": [],
                "error": error[:500],
            }
    return {
        "ok": True,
        "seconds": round(time.monotonic() - start, 1),
        "tools": tools,
        "error": None,
    }
