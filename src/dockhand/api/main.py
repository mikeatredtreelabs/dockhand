"""The FastAPI application: the backend behind the operations console and brand portal.

Run locally with:  uv run --env-file .env uvicorn dockhand.api.main:app --reload
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from dockhand.api import (
    admin,
    auth,
    console,
    demo,
    demo_requests,
    factory,
    insights,
    oauth,
    plans,
    portal,
    subscription,
    tokens,
    warehouse,
)
from dockhand.api.settings import Settings, get_settings
from dockhand.mcp import endpoint as mcp_endpoint
from dockhand.mcp import oauth as mcp_oauth


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # The MCP server at /mcp runs inside this app (decision 0030)
    async with mcp_endpoint.running():
        yield


app = FastAPI(title="Dockhand", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(warehouse.router)
app.include_router(console.router)
app.include_router(insights.router)
app.include_router(portal.router)
app.include_router(admin.router)
app.include_router(subscription.router)
app.include_router(demo_requests.router)
app.include_router(plans.router)
app.include_router(factory.router)
app.include_router(demo.router)
app.include_router(tokens.router)
app.include_router(oauth.router)


def _settings() -> Settings:
    # Tests switch settings through FastAPI's dependency overrides; read them the same way
    return app.dependency_overrides.get(get_settings, get_settings)()


# The MCP server (decision 0030): AI assistants such as Claude Code connect here with a
# person's access token. It checks its own requests (mcp/endpoint.py).
MCP_PATH = "/mcp"
app.add_route(MCP_PATH, mcp_endpoint.McpEndpoint(_settings), methods=["GET", "POST", "DELETE"])

# OAuth for the MCP server (decision 0031): the standard addresses an assistant uses to
# register, send the person to sign in, and get keys. The MCP library answers them
# (mcp/oauth.py); the person signs in and clicks Allow on the website's /connect page.
_oauth = mcp_oauth.OAuthEndpoints(_settings)
for _path in mcp_oauth.PATHS:
    app.add_route(_path, _oauth, methods=["GET", "POST", "OPTIONS"])
# Called by assistants, never by a browser with the session cookie, so the cookie's
# cross-site check does not apply; they work in the live demo too
NO_COOKIE_PATHS = {MCP_PATH, *mcp_oauth.PATHS}

# Requests that change something must carry this header. A web page on another site cannot
# add a custom header to a request to us without the browser first asking our permission
# (a CORS preflight), which we never give, so this blocks cross-site request forgery even
# in a browser that ignores the cookie's SameSite setting.
CSRF_HEADER = "x-requested-with"
CSRF_VALUE = "dockhand"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",  # the browser must not guess a response's type
    "X-Frame-Options": "DENY",  # no other site may show our pages inside a frame
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",  # tenant data is never kept in shared or browser caches
}


# In the live demo (decision 0026) the only requests that may change anything: entering the
# demo, signing out, and the website's "request a demo" form. Everything else that is not a
# read, password sign-in included, is refused here, before any route runs.
DEMO_ALLOWED_CHANGES = {
    "/api/demo/enter",
    "/api/auth/sign-out",
    "/api/demo-requests",
    # Connecting an assistant to the demo as one of its roles (decision 0031)
    "/api/oauth/demo-allow",
}
DEMO_REFUSAL = "This is a read-only demo, so nothing can be changed here."


def _demo_mode() -> bool:
    return _settings().demo_mode


@app.middleware("http")
async def protect(request: Request, call_next: Callable[[Request], Awaitable[Response]]):
    # /mcp and OAuth's addresses are called by assistants, never with the session cookie,
    # so the cookie's cross-site check does not apply; mcp/endpoint.py checks the token,
    # Origin and Host, and the MCP library checks every OAuth request.
    changes = request.method not in SAFE_METHODS and request.url.path not in NO_COOKIE_PATHS
    if changes and request.headers.get(CSRF_HEADER) != CSRF_VALUE:
        response: Response = JSONResponse(
            status_code=403, content={"detail": "Missing the X-Requested-With header."}
        )
    elif changes and request.url.path not in DEMO_ALLOWED_CHANGES and _demo_mode():
        response = JSONResponse(status_code=403, content={"detail": DEMO_REFUSAL})
    else:
        response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


@app.get("/health")
def health() -> dict[str, str]:
    """Report that the API is running. Used by CI, Docker and later the hosting platform."""
    return {"status": "ok"}
