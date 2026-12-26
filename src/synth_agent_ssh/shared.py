"""HTTP mode: one process for all clients of one user, behind a local MCP gateway.

It listens on 127.0.0.1 only and answers nobody without the bearer from its environment. It keeps no
sessions: every tool takes its checkout and peer as arguments, so a call needs nothing from an earlier one.
"""
from __future__ import annotations

import hmac
import os
import sys
from typing import Any

import uvicorn
from mcp.server import MCPServer
from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse

PREFIX = "SYNTH_AGENT_SSH_MCP"
LOOPBACK = "127.0.0.1"


class Guard:
    """Refuses a request by its headers, before any of the body is read."""

    def __init__(self, app: Any, port: int, token: str) -> None:
        self.app = app
        self.host = f"{LOOPBACK}:{port}"
        self.authorization = f"Bearer {token}".encode()

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        app = self.app
        if scope["type"] == "http":
            app = self.refusal(scope) or app
        await app(scope, receive, send)

    def refusal(self, scope: Any) -> PlainTextResponse | None:
        headers = Headers(scope=scope)
        if headers.getlist("host") != [self.host]:
            return PlainTextResponse("wrong host", 421)
        if "origin" in headers:
            return PlainTextResponse("no web pages", 403)
        if scope["path"] == "/healthCheck":
            return PlainTextResponse("ok")
        given = headers.get("authorization", "").encode("latin-1")
        if not hmac.compare_digest(given, self.authorization):
            return PlainTextResponse("wrong bearer", 401)
        # Without sessions there is nothing to stream or to delete.
        if scope["path"] == "/mcp" and scope["method"] != "POST":
            return PlainTextResponse("only POST", 405)
        return None


def serve(mcp: MCPServer) -> None:
    # Taken out of the environment, so the helper, ssh and git never get it.
    token = os.environ.pop(f"{PREFIX}_TOKEN", "")
    port = os.environ.get(f"{PREFIX}_PORT", "")
    if not token.strip():
        sys.exit(f"HTTP mode needs a bearer in {PREFIX}_TOKEN.")
    if not (port.isascii() and port.isdigit() and 0 < int(port) < 65536):
        sys.exit(f"HTTP mode needs a port in {PREFIX}_PORT.")
    if os.environ.get(f"{PREFIX}_HOST", LOOPBACK) != LOOPBACK:
        sys.exit(f"{PREFIX}_HOST must be {LOOPBACK}.")
    uvicorn.run(
        Guard(mcp.streamable_http_app(stateless_http=True, host=LOOPBACK), int(port), token),
        host=LOOPBACK,
        port=int(port),
        # Python's usual loop on Windows closes the port for good when a client resets its connection at
        # once. This one doesn't. It can't start programs with asyncio, but the runner uses threads.
        loop="asyncio:SelectorEventLoop",
        log_level="warning",
        access_log=False,
        proxy_headers=False,
        timeout_graceful_shutdown=2,
    )
