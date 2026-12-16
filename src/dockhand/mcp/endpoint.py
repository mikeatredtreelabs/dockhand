"""The /mcp address on the FastAPI app (decision 0030).

An AI assistant (the MCP host, for example Claude Code) sends every MCP message here as an
HTTP POST, with the person's personal access token in an `Authorization: Bearer ...` header.
This file checks the request before the MCP library sees it:

1. Not in the live demo. The hosted demo offers no MCP server (decision 0030), so /mcp
   answers 404 there.
2. Where the request came from. A web page must never reach the server: a browser always
   sends an `Origin` header on such a request, and an MCP host does not, so any request
   with one is refused. The `Host` header must be one this server answers to
   (MCP_ALLOWED_HOSTS), which stops a malicious website from pointing its own domain name
   at a server on someone's computer (DNS rebinding).
3. Who is calling. The token must belong to an active user (accounts/tokens.py). The
   session cookie is ignored here, so a signed-in browser cannot be used to call /mcp.

It then puts the caller where the tools can find it (server.caller) and hands the request
to the MCP library, which reads the message, runs the tool and writes the answer.

The library runs "stateless": each request stands alone, with no session kept between
requests, so it works the same on one laptop or behind a host that runs many copies.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import anyio.to_thread
from mcp.server.transport_security import TransportSecuritySettings
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from dockhand.accounts.tokens import token_user
from dockhand.api.db import connect_auth
from dockhand.api.settings import Settings
from dockhand.mcp.server import Caller, caller, server

# This file checks Host and Origin itself (above), from the settings of each request, so
# the library's own check of them is off; it still checks each message's content type.
_LIBRARY_CHECKS = TransportSecuritySettings(enable_dns_rebinding_protection=False)


def _host_allowed(host: str | None, allowed: tuple[str, ...]) -> bool:
    """True if the Host header is an allowed name, with any port ("localhost:8000")."""
    if not host:
        return False
    name = host if host.endswith("]") else host.rsplit(":", 1)[0]
    return name in allowed


def _check_token(settings: Settings, token: str):
    with connect_auth(settings.auth_database_url) as conn:
        return token_user(conn, token)


def _refuse(status: int, message: str, bearer: bool = False) -> JSONResponse:
    headers = {"WWW-Authenticate": 'Bearer realm="dockhand"'} if bearer else None
    return JSONResponse({"detail": message}, status_code=status, headers=headers)


class McpEndpoint:
    """The ASGI app behind /mcp. `settings` returns the settings for this request (tests
    replace them, as for the rest of the API)."""

    def __init__(self, settings: Callable[[], Settings]):
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        settings = self.settings()
        headers = Headers(scope=scope)
        response = None
        user = None
        if settings.demo_mode:
            response = _refuse(404, "Not found.")
        elif headers.get("origin") is not None:
            response = _refuse(403, "Browsers may not call the MCP server.")
        elif not _host_allowed(headers.get("host"), settings.mcp_allowed_hosts):
            response = _refuse(421, "Unknown host.")
        else:
            scheme, _, token = headers.get("authorization", "").partition(" ")
            if scheme.lower() == "bearer" and token:
                # The database check blocks, so it runs on a worker thread
                user = await anyio.to_thread.run_sync(_check_token, settings, token.strip())
            if user is None:
                response = _refuse(401, "A valid Dockhand access token is needed.", bearer=True)
        if response is not None:
            await response(scope, receive, send)
            return
        person, token_number = user
        reset = caller.set(Caller(person, token_number, settings))
        try:
            await server.session_manager.handle_request(scope, receive, send)
        finally:
            caller.reset(reset)


@asynccontextmanager
async def running() -> AsyncIterator[None]:
    """Start the MCP library for as long as the app runs (the FastAPI app's lifespan).

    A fresh one each time the app starts, since the library can be started only once."""
    server.streamable_http_app(
        stateless_http=True, json_response=True, transport_security=_LIBRARY_CHECKS
    )
    async with server.session_manager.run():
        yield
