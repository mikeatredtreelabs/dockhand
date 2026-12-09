"""Sign in, sign out, and who is signed in.

The browser gets a session cookie that page scripts cannot read (HttpOnly), that is sent
only over HTTPS (Secure, outside local development), and that the browser leaves off
requests started by other websites (SameSite=Strict). The cookie holds a random token;
the database keeps only its fingerprint (accounts/store.py).
"""

from collections.abc import Callable
from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from dockhand.accounts import store
from dockhand.accounts.passwords import WeakPassword
from dockhand.accounts.roles import PERMISSIONS, allowed
from dockhand.accounts.store import User
from dockhand.api.db import connect_auth
from dockhand.api.settings import Settings, get_settings

COOKIE_NAME = "dockhand_session"

router = APIRouter(prefix="/api")


class SignIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


class Me(BaseModel):
    user_number: str
    email: str
    name: str
    threepl_id: str
    brand_id: str | None
    role: str
    permissions: list[str]
    must_change_password: bool
    demo_mode: bool = False  # the read-only live demo (decision 0026)


class ChangePassword(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=1, max_length=1024)


def me_response(user: User, demo_mode: bool = False) -> Me:
    return Me(
        user_number=user.user_number,
        email=user.email,
        name=user.name,
        threepl_id=user.threepl_id,
        brand_id=user.brand_id,
        role=user.role,
        permissions=sorted(p for p in PERMISSIONS if allowed(user.role, p)),
        must_change_password=user.must_change_password,
        demo_mode=demo_mode,
    )


def current_user(
    settings: Annotated[Settings, Depends(get_settings)],
    session: Annotated[str | None, Cookie(alias=COOKIE_NAME)] = None,
) -> User:
    """The signed-in user, from the session cookie. 401 if there is no valid session."""
    if not session or len(session) > 100:
        raise HTTPException(status_code=401, detail="Not signed in.")
    with connect_auth(settings.auth_database_url) as conn:
        user = store.session_user(conn, session)
    if user is None:
        raise HTTPException(status_code=401, detail="Not signed in.")
    return user


def requires(permission: str) -> Callable[..., User]:
    """A dependency that lets the request through only if the user's role has the
    permission (accounts/roles.py), and the user is not still on a temporary password.
    403 otherwise."""

    def check(user: Annotated[User, Depends(current_user)]) -> User:
        if user.must_change_password:
            raise HTTPException(status_code=403, detail="Choose a new password first.")
        if not allowed(user.role, permission):
            raise HTTPException(status_code=403, detail="Your role does not allow this.")
        return user

    return check


@router.post("/auth/sign-in")
def sign_in(
    body: SignIn, response: Response, settings: Annotated[Settings, Depends(get_settings)]
) -> Me:
    with connect_auth(settings.auth_database_url) as conn:
        try:
            token, user = store.sign_in(conn, body.email, body.password)
        except store.TooManyAttempts:
            raise HTTPException(
                status_code=429, detail="Too many attempts. Try again in 15 minutes."
            ) from None
        except store.SignInRefused:
            raise HTTPException(
                status_code=401, detail="That email and password do not match."
            ) from None
    set_session_cookie(response, token, settings)
    return me_response(user)


def set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=int(store.SESSION_LIFETIME.total_seconds()),
        httponly=True,
        secure=settings.secure_cookies,
        samesite="strict",
        path="/",
    )


@router.post("/auth/change-password")
def change_password(
    body: ChangePassword,
    response: Response,
    user: Annotated[User, Depends(current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Me:
    """Replace your own password. Every other session ends; this browser gets a new one."""
    with connect_auth(settings.auth_database_url) as conn:
        try:
            token = store.change_password(
                conn, user.user_number, body.current_password, body.new_password
            )
        except store.WrongPassword:
            raise HTTPException(status_code=400, detail="Your current password is wrong.") from None
        except WeakPassword as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
    set_session_cookie(response, token, settings)
    return me_response(replace(user, must_change_password=False))


@router.post("/auth/sign-out", status_code=204)
def sign_out(
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    session: Annotated[str | None, Cookie(alias=COOKIE_NAME)] = None,
) -> None:
    if session and len(session) <= 100:
        with connect_auth(settings.auth_database_url) as conn:
            store.sign_out(conn, session)
    response.delete_cookie(
        COOKIE_NAME, httponly=True, secure=settings.secure_cookies, samesite="strict", path="/"
    )


@router.get("/me")
def me(
    user: Annotated[User, Depends(current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Me:
    return me_response(user, settings.demo_mode)
