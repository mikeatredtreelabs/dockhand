"""The Tokens pages' API (decision 0031): access tokens for the MCP server.

Everyone signed in can make, see and revoke their own tokens (/api/tokens), and see and
revoke the assistants they connected with OAuth (/api/connections). Making one asks
for the person's password again. A 3PL's admins also see and revoke every token of their
3PL's people and their connections, and read its MCP call log (/api/admin/tokens,
/api/admin/connections, /api/admin/mcp-calls). The
rules are in accounts/tokens.py.

The token itself is in exactly one answer, the one that makes it; Dockhand keeps only its
fingerprint, so it can never be shown again.

In the live demo the MCP server is off (it answers 404), so these pages are too.
"""

from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field

from dockhand.accounts import oauth, tokens
from dockhand.accounts.store import TooManyAttempts, User, WrongPassword
from dockhand.api.admin import Admin, admin_desk
from dockhand.api.auth import requires
from dockhand.api.db import connect_auth
from dockhand.api.settings import Settings, get_settings


def not_in_demo(settings: Annotated[Settings, Depends(get_settings)]) -> None:
    if settings.demo_mode:
        raise HTTPException(status_code=404, detail="Not available in the live demo.")


router = APIRouter(dependencies=[Depends(not_in_demo)])

Person = Annotated[User, Depends(requires("manage_own_tokens"))]
SettingsDep = Annotated[Settings, Depends(get_settings)]
TokenNumber = Annotated[str, Path(pattern=r"^TOK-\d{6}$")]
ConnectionNumber = Annotated[str, Path(pattern=r"^CON-\d{6}$")]


class TokenOut(BaseModel):
    token_number: str
    name: str
    email: str
    label: str
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    revoked_by: str | None


class ConnectionOut(BaseModel):
    """An assistant connected with OAuth (decision 0031): no key, ever."""

    grant_number: str
    name: str
    email: str
    client_name: str
    decided_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    revoked_by: str | None


class OwnTokens(BaseModel):
    tokens: list[TokenOut]
    connections: list[ConnectionOut]
    mcp_url: str
    default_days: int = tokens.TOKEN_LIFETIME.days
    max_days: int = tokens.MAX_LIFETIME.days
    max_active: int = tokens.MAX_ACTIVE_TOKENS
    # Each limit as (window in seconds, most calls in it), from tokens.CALL_LIMITS
    call_limits: list[tuple[int, int]] = [
        (int(window.total_seconds()), most) for window, most in tokens.CALL_LIMITS
    ]


class NewToken(BaseModel):
    label: str = Field(min_length=1, max_length=100)
    days: int = Field(default=tokens.TOKEN_LIFETIME.days, ge=1, le=tokens.MAX_LIFETIME.days)
    password: str = Field(min_length=1, max_length=200)


class MadeToken(BaseModel):
    token: TokenOut
    secret: str  # the token itself, shown once; never stored or logged


class CallOut(BaseModel):
    user_number: str
    name: str
    token_number: str
    tool: str
    inputs: dict[str, Any]
    outcome: str
    called_at: datetime


def _out(row: tokens.TokenRow) -> TokenOut:
    return TokenOut(
        token_number=row.token_number,
        name=row.name,
        email=row.email,
        label=row.label,
        created_at=row.created_at,
        expires_at=row.expires_at,
        last_used_at=row.last_used_at,
        revoked_at=row.revoked_at,
        revoked_by=row.revoked_by,
    )


def _connection(row: oauth.Connection) -> ConnectionOut:
    return ConnectionOut(
        grant_number=row.grant_number,
        name=row.name,
        email=row.email,
        client_name=row.client_name,
        decided_at=row.decided_at,
        last_used_at=row.last_used_at,
        revoked_at=row.revoked_at,
        revoked_by=row.revoked_by,
    )


# --- Your own tokens: the login desk, always for the signed-in person ---------------------


@router.get("/api/tokens")
def own_tokens(person: Person, settings: SettingsDep) -> OwnTokens:
    with connect_auth(settings.auth_database_url) as conn:
        found = tokens.own_tokens(conn, person.user_number)
        connected = oauth.own_connections(conn, person.user_number)
    return OwnTokens(
        tokens=[_out(t) for t in found],
        connections=[_connection(c) for c in connected],
        mcp_url=settings.mcp_url,
    )


@router.post("/api/tokens", status_code=201)
def make_token(body: NewToken, person: Person, settings: SettingsDep) -> MadeToken:
    with connect_auth(settings.auth_database_url) as conn:
        try:
            row, secret = tokens.create_own_token(
                conn, person, body.label, timedelta(days=body.days), body.password
            )
        except TooManyAttempts:
            detail = "Too many wrong passwords. Try again in 15 minutes."
            raise HTTPException(status_code=429, detail=detail) from None
        except WrongPassword:
            raise HTTPException(status_code=400, detail="Your password is wrong.") from None
        except tokens.TokenRefused as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
    return MadeToken(token=_out(row), secret=secret)


@router.post("/api/tokens/{token_number}/revoke")
def revoke_own(token_number: TokenNumber, person: Person, settings: SettingsDep) -> TokenOut:
    with connect_auth(settings.auth_database_url) as conn:
        try:
            row = tokens.revoke_own_token(conn, person.user_number, token_number)
        except LookupError:
            detail = "You have no such token still working."
            raise HTTPException(status_code=404, detail=detail) from None
    return _out(row)


@router.post("/api/connections/{grant_number}/revoke")
def revoke_own_connection(
    grant_number: ConnectionNumber, person: Person, settings: SettingsDep
) -> ConnectionOut:
    with connect_auth(settings.auth_database_url) as conn:
        try:
            row = oauth.revoke_own_connection(conn, person.user_number, grant_number)
        except LookupError:
            detail = "You have no such connection still working."
            raise HTTPException(status_code=404, detail=detail) from None
    return _connection(row)


# --- The 3PL's tokens and call log: admins only, the admin desk ---------------------------


@router.get("/api/admin/tokens")
def threepl_tokens(admin: Admin, settings: SettingsDep) -> list[TokenOut]:
    with admin_desk(settings, admin) as conn:
        return [_out(t) for t in tokens.threepl_tokens(conn, admin)]


@router.post("/api/admin/tokens/{token_number}/revoke")
def admin_revoke(token_number: TokenNumber, admin: Admin, settings: SettingsDep) -> TokenOut:
    with admin_desk(settings, admin) as conn:
        try:
            return _out(tokens.admin_revoke_token(conn, admin, token_number))
        except LookupError:
            detail = "Your 3PL has no such token still working."
            raise HTTPException(status_code=404, detail=detail) from None


@router.get("/api/admin/mcp-calls")
def mcp_calls(admin: Admin, settings: SettingsDep) -> list[CallOut]:
    with admin_desk(settings, admin) as conn:
        return [CallOut(**vars(c)) for c in tokens.recent_calls(conn, admin)]


@router.get("/api/admin/connections")
def threepl_connections(admin: Admin, settings: SettingsDep) -> list[ConnectionOut]:
    with admin_desk(settings, admin) as conn:
        return [_connection(c) for c in oauth.threepl_connections(conn, admin)]


@router.post("/api/admin/connections/{grant_number}/revoke")
def admin_revoke_connection(
    grant_number: ConnectionNumber, admin: Admin, settings: SettingsDep
) -> ConnectionOut:
    with admin_desk(settings, admin) as conn:
        try:
            return _connection(oauth.admin_revoke_connection(conn, admin, grant_number))
        except LookupError:
            detail = "Your 3PL has no such connection still working."
            raise HTTPException(status_code=404, detail=detail) from None
