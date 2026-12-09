"""The FastAPI application: the backend behind the operations console and brand portal.

Run locally with:  uv run --env-file .env uvicorn dockhand.api.main:app --reload
"""

from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from dockhand.api import (
    admin,
    auth,
    console,
    demo_requests,
    insights,
    plans,
    portal,
    subscription,
    warehouse,
)

app = FastAPI(title="Dockhand")
app.include_router(auth.router)
app.include_router(warehouse.router)
app.include_router(console.router)
app.include_router(insights.router)
app.include_router(portal.router)
app.include_router(admin.router)
app.include_router(subscription.router)
app.include_router(demo_requests.router)
app.include_router(plans.router)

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


@app.middleware("http")
async def protect(request: Request, call_next: Callable[[Request], Awaitable[Response]]):
    if request.method not in SAFE_METHODS and request.headers.get(CSRF_HEADER) != CSRF_VALUE:
        response: Response = JSONResponse(
            status_code=403, content={"detail": "Missing the X-Requested-With header."}
        )
    else:
        response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


@app.get("/health")
def health() -> dict[str, str]:
    """Report that the API is running. Used by CI, Docker and later the hosting platform."""
    return {"status": "ok"}
