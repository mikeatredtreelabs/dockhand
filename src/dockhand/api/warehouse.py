"""Warehouse data for signed-in users: brands, stock and exceptions.

Two walls keep tenants apart. Each query (warehouse/store.py) filters by the user's 3PL and
brand in its WHERE clause, and the database's row-level security filters again, from the
scope set on the connection (api/db.py). Either one alone would be enough; a bug has to
beat both.
"""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from dockhand.accounts.store import User
from dockhand.api.auth import requires
from dockhand.api.db import brand_scope, scoped_connection
from dockhand.api.settings import Settings, get_settings
from dockhand.warehouse import store

router = APIRouter(prefix="/api")

Viewer = Annotated[User, Depends(requires("view_warehouse"))]
SettingsDep = Annotated[Settings, Depends(get_settings)]


class Brand(BaseModel):
    id: str
    name: str


class Shelf(BaseModel):
    sku: str
    description: str
    brand_id: str
    location: str
    on_hand: int


class ExceptionSummary(BaseModel):
    exception_number: str
    brand_id: str
    type: str
    status: str
    created_at: datetime


@router.get("/brands")
def brands(user: Viewer, settings: SettingsDep) -> list[Brand]:
    with scoped_connection(settings.web_database_url, user) as conn:
        rows = store.brands(conn, user.threepl_id, brand_scope(user), user.brand_id)
    return [Brand(**r) for r in rows]


@router.get("/inventory")
def inventory(user: Viewer, settings: SettingsDep) -> list[Shelf]:
    with scoped_connection(settings.web_database_url, user) as conn:
        rows = store.shelves(conn, user.threepl_id, brand_scope(user), user.brand_id)
    return [Shelf(**r) for r in rows]


@router.get("/exceptions")
def exceptions(
    user: Viewer, settings: SettingsDep, status: Literal["open", "resolved"] = "open"
) -> list[ExceptionSummary]:
    with scoped_connection(settings.web_database_url, user) as conn:
        rows = store.exceptions(conn, user.threepl_id, brand_scope(user), user.brand_id, status)
    return [ExceptionSummary(**r) for r in rows]
