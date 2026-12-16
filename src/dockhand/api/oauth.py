"""The website's Allow page API, for connecting an assistant with OAuth (decision 0031).

When an assistant such as Claude asks to connect, Dockhand's /authorize (mcp/oauth.py) sends
the person's browser to the website's /connect page, with a request key in the address.
That page uses these endpoints:

- GET  /api/oauth/requests/{key}: which app is asking, where it will send the person back,
  and who is signed in (if anyone). Needs no sign-in, so the page can show it first.
- POST /api/oauth/requests/{key}/decision: the signed-in person's Allow or Deny. Answers
  with the address to send the browser to: back to the app, with a one-time code or with
  "access denied".
- POST /api/oauth/demo-allow: in the live demo only, Allow as one of the demo's roles, as
  the /demo page signs visitors in (no password).

The person can only ever allow an app to read as themselves: the user comes from the
session (or, in the demo, from a fixed list), never from the request.
"""

from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Cookie, Depends, HTTPException, Path
from mcp.server.auth.provider import construct_redirect_uri
from pydantic import BaseModel, Field

from dockhand.accounts import oauth, store
from dockhand.accounts.roles import allowed
from dockhand.accounts.store import User
from dockhand.api.auth import COOKIE_NAME, Me, me_response
from dockhand.api.db import connect_auth
from dockhand.api.demo import DEMO_LOGINS
from dockhand.api.settings import Settings, get_settings

router = APIRouter(prefix="/api/oauth")

SettingsDep = Annotated[Settings, Depends(get_settings)]
RequestKey = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{20,100}$")]

# Who may connect an assistant: the same people who may make an access token
CONNECT_PERMISSION = "manage_own_tokens"


class RequestOut(BaseModel):
    client_name: str
    redirect_host: str  # where the app will send the person back, shown on the Allow page
    demo_mode: bool
    you: Me | None  # the signed-in person, if any


class Decision(BaseModel):
    allow: bool


class DemoAllow(BaseModel):
    request: str = Field(pattern=r"^[A-Za-z0-9_-]{20,100}$")
    role: Literal["supervisor", "admin", "brand"]


class Redirect(BaseModel):
    redirect_to: str


def _signed_in(settings: Settings, session: str | None) -> User | None:
    if not session or len(session) > 100:
        return None
    with connect_auth(settings.auth_database_url) as conn:
        return store.session_user(conn, session)


def _waiting(settings: Settings, key: str) -> oauth.Request:
    with connect_auth(settings.auth_database_url) as conn:
        found = oauth.waiting_request(conn, key)
    if found is None:
        detail = "This request has expired or was already answered. Start again from the app."
        raise HTTPException(status_code=404, detail=detail)
    return found


def _decide(settings: Settings, key: str, user: User, allow: bool) -> Redirect:
    with connect_auth(settings.auth_database_url) as conn:
        try:
            redirect_uri, code, state = oauth.decide(conn, key, user, allow)
        except LookupError:
            detail = "This request has expired or was already answered. Start again from the app."
            raise HTTPException(status_code=404, detail=detail) from None
    if code is None:
        target = construct_redirect_uri(
            redirect_uri, error="access_denied", error_description="The person said no.",
            state=state,
        )  # fmt: skip
    else:
        target = construct_redirect_uri(redirect_uri, code=code, state=state)
    return Redirect(redirect_to=target)


@router.get("/requests/{key}")
def request_info(
    key: RequestKey,
    settings: SettingsDep,
    session: Annotated[str | None, Cookie(alias=COOKIE_NAME)] = None,
) -> RequestOut:
    found = _waiting(settings, key)
    user = None if settings.demo_mode else _signed_in(settings, session)
    return RequestOut(
        client_name=found.client_name,
        redirect_host=urlsplit(found.redirect_uri).netloc,
        demo_mode=settings.demo_mode,
        you=me_response(user, settings.demo_mode) if user else None,
    )


@router.post("/requests/{key}/decision")
def decide(
    key: RequestKey,
    body: Decision,
    settings: SettingsDep,
    session: Annotated[str | None, Cookie(alias=COOKIE_NAME)] = None,
) -> Redirect:
    user = _signed_in(settings, session)
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in first.")
    if user.must_change_password:
        raise HTTPException(status_code=403, detail="Choose a new password first.")
    if body.allow and not allowed(user.role, CONNECT_PERMISSION):
        raise HTTPException(status_code=403, detail="Your role does not allow this.")
    return _decide(settings, key, user, body.allow)


@router.post("/demo-allow")
def demo_allow(body: DemoAllow, settings: SettingsDep) -> Redirect:
    if not settings.demo_mode:
        raise HTTPException(status_code=404, detail="Not found.")
    with connect_auth(settings.auth_database_url) as conn:
        user = oauth.demo_user(conn, DEMO_LOGINS[body.role])
    if user is None:
        raise HTTPException(status_code=503, detail="The demo isn't set up.")
    return _decide(settings, body.request, user, True)
