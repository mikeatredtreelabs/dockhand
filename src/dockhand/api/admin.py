"""Tenant admin's API: a 3PL's admins manage their own users (Phase 5 step 4,
decision 0023). The rules and the change log are in accounts/admin.py."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from dockhand.accounts import admin as accounts_admin
from dockhand.accounts import agent_settings
from dockhand.accounts.store import User
from dockhand.api.auth import requires
from dockhand.api.db import scoped_connection
from dockhand.api.settings import Settings, get_settings

router = APIRouter(prefix="/api/admin")

Admin = Annotated[User, Depends(requires("manage_tenant"))]
SettingsDep = Annotated[Settings, Depends(get_settings)]


@contextmanager
def admin_desk(settings: Settings, admin: User) -> Iterator[psycopg.Connection]:
    """The admin desk, scoped to the admin's 3PL and, for the users table's policy, their
    own user number (so the database refuses changes to their own login)."""
    with scoped_connection(settings.admin_database_url, admin, read_only=False) as conn:
        conn.execute("SELECT set_config('dockhand.user_number', %s, true)", (admin.user_number,))
        yield conn


class UserOut(BaseModel):
    user_number: str
    email: str
    name: str
    brand_id: str | None
    role: str
    created_at: datetime
    disabled: bool
    must_change_password: bool
    is_you: bool


class Users(BaseModel):
    users: list[UserOut]
    brands: dict[str, str]


class NewUser(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    name: str = Field(min_length=1, max_length=100)
    role: str
    brand_id: str | None = None


class UserChange(BaseModel):
    role: str | None = None
    brand_id: str | None = None
    disabled: bool | None = None


class WithPassword(BaseModel):
    user: UserOut
    temporary_password: str  # shown once; never stored or logged


class ChangeOut(BaseModel):
    change_number: str
    changed_by: str
    subject: str
    field: str
    old_value: str | None
    new_value: str | None
    changed_at: datetime


def _out(user: accounts_admin.ManagedUser, admin: User) -> UserOut:
    return UserOut(
        user_number=user.user_number,
        email=user.email,
        name=user.name,
        brand_id=user.brand_id,
        role=user.role,
        created_at=user.created_at,
        disabled=user.disabled,
        must_change_password=user.must_change_password,
        is_you=user.user_number == admin.user_number,
    )


def _refuse(error: Exception) -> HTTPException:
    if isinstance(error, accounts_admin.NotFound):
        return HTTPException(status_code=404, detail="No such user.")
    if isinstance(error, accounts_admin.EmailTaken):
        return HTTPException(status_code=409, detail=str(error))
    return HTTPException(status_code=422, detail=str(error))


@router.get("/users")
def users(admin: Admin, settings: SettingsDep) -> Users:
    with admin_desk(settings, admin) as conn:
        found = accounts_admin.list_users(conn, admin)
        brands = accounts_admin.brands(conn, admin)
    return Users(users=[_out(u, admin) for u in found], brands=brands)


@router.post("/users", status_code=201)
def add_user(body: NewUser, admin: Admin, settings: SettingsDep) -> WithPassword:
    with admin_desk(settings, admin) as conn:
        try:
            user, password = accounts_admin.add_user(
                conn, admin, email=body.email, name=body.name, role=body.role,
                brand_id=body.brand_id,
            )  # fmt: skip
        except accounts_admin.AdminError as error:
            raise _refuse(error) from None
    return WithPassword(user=_out(user, admin), temporary_password=password)


@router.patch("/users/{user_number}")
def change_user(user_number: str, body: UserChange, admin: Admin, settings: SettingsDep) -> UserOut:
    with admin_desk(settings, admin) as conn:
        try:
            user = accounts_admin.change_user(
                conn, admin, user_number, role=body.role, brand_id=body.brand_id,
                disabled=body.disabled,
            )  # fmt: skip
        except (accounts_admin.AdminError, accounts_admin.NotFound) as error:
            raise _refuse(error) from None
    return _out(user, admin)


@router.post("/users/{user_number}/temporary-password")
def reset_password(user_number: str, admin: Admin, settings: SettingsDep) -> WithPassword:
    with admin_desk(settings, admin) as conn:
        try:
            password = accounts_admin.reset_password(conn, admin, user_number)
            user = [u for u in accounts_admin.list_users(conn, admin)
                    if u.user_number == user_number][0]  # fmt: skip
        except (accounts_admin.AdminError, accounts_admin.NotFound) as error:
            raise _refuse(error) from None
    return WithPassword(user=_out(user, admin), temporary_password=password)


@router.get("/changes")
def changes(admin: Admin, settings: SettingsDep) -> list[ChangeOut]:
    with admin_desk(settings, admin) as conn:
        found = accounts_admin.list_changes(conn, admin)
    return [ChangeOut(**vars(c)) for c in found]


# --- Agent settings (step 4b) ----------------------------------------------------------


class AgentSettingsOut(BaseModel):
    actions: dict[str, bool]
    approval_limit_cents: int | None
    monthly_usd: Decimal
    run_max_usd: Decimal
    run_max_turns: int
    # The ceilings, so the page can show them; the database enforces them
    max_approval_limit_cents: int = agent_settings.MAX_LIMIT_CENTS
    max_monthly_usd: Decimal = agent_settings.MAX_MONTHLY_USD
    max_run_usd: Decimal = agent_settings.MAX_RUN_USD
    max_run_turns: int = agent_settings.MAX_RUN_TURNS


class AgentSettingsChange(BaseModel):
    actions: dict[str, bool] | None = None
    approval_limit_cents: int | None = None
    monthly_usd: Decimal | None = Field(default=None, max_digits=10, decimal_places=2)
    run_max_usd: Decimal | None = Field(default=None, max_digits=10, decimal_places=2)
    run_max_turns: int | None = None


def _settings_out(found: agent_settings.AgentSettings) -> AgentSettingsOut:
    return AgentSettingsOut(**vars(found))


@router.get("/agent-settings")
def get_agent_settings(admin: Admin, settings: SettingsDep) -> AgentSettingsOut | None:
    """The 3PL's agent settings, or null if its agents are not set up (no AI budget)."""
    with admin_desk(settings, admin) as conn:
        try:
            return _settings_out(agent_settings.load(conn, admin))
        except agent_settings.NotSetUp:
            return None


@router.patch("/agent-settings")
def change_agent_settings(
    body: AgentSettingsChange, admin: Admin, settings: SettingsDep
) -> AgentSettingsOut:
    with admin_desk(settings, admin) as conn:
        try:
            changed = agent_settings.change(conn, admin, **body.model_dump())
        except agent_settings.NotSetUp:
            detail = "Agents are not set up for this 3PL."
            raise HTTPException(status_code=404, detail=detail) from None
        except accounts_admin.AdminError as error:
            raise _refuse(error) from None
    return _settings_out(changed)
