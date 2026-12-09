"""The public live demo's way in (Phase 5 step 7, decision 0026).

When demo mode is on, a visitor picks a role on the website's /demo page and is signed in
to one of the demo logins, with no password to type. What they can then do is limited
twice over: the API refuses every request that would change something (main.py), and on
the hosted database the desks that write are set to read-only transactions.

The visitor chooses only a role from a fixed list; the email it maps to is in this file.
With demo mode off (local development and tests by default) these endpoints answer 404.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from dockhand.accounts import store
from dockhand.api.auth import Me, me_response, set_session_cookie
from dockhand.api.db import connect_auth
from dockhand.api.settings import Settings, get_settings

router = APIRouter(prefix="/api/demo")

# Which demo login each button signs in to: a supervisor and an admin of Red Clay
# Fulfillment, and a brand user of Kettle Ridge Coffee (accounts/demo.py)
DEMO_LOGINS = {
    "supervisor": "supervisor@redclay.example",
    "admin": "admin@redclay.example",
    "brand": "kettle-ridge@brands.example",
}

SettingsDep = Annotated[Settings, Depends(get_settings)]


class DemoStatus(BaseModel):
    enabled: bool


class Enter(BaseModel):
    role: Literal["supervisor", "admin", "brand"]


@router.get("")
def demo_status(settings: SettingsDep) -> DemoStatus:
    """Whether this server is the live demo, so the /demo page can say so."""
    return DemoStatus(enabled=settings.demo_mode)


@router.post("/enter")
def enter(body: Enter, response: Response, settings: SettingsDep) -> Me:
    if not settings.demo_mode:
        raise HTTPException(status_code=404, detail="Not found.")
    with connect_auth(settings.auth_database_url) as conn:
        try:
            token, user = store.open_demo_session(conn, DEMO_LOGINS[body.role])
        except store.DemoBusy:
            raise HTTPException(
                status_code=429, detail="The demo is busy right now. Please try again later."
            ) from None
        except LookupError:
            raise HTTPException(status_code=503, detail="The demo isn't set up.") from None
    set_session_cookie(response, token, settings)
    return me_response(user, demo_mode=True)
