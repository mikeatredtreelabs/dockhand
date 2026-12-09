"""Warehouse data for signed-in users: brands, stock and exceptions.

Two walls keep tenants apart. Each query filters by the user's 3PL and brand in its WHERE
clause, and the database's row-level security filters again, from the scope set on the
connection (api/db.py). Either one alone would be enough; a bug has to beat both.
"""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from dockhand.accounts.store import User
from dockhand.api.auth import requires
from dockhand.api.db import brand_scope, scoped_connection
from dockhand.api.settings import Settings, get_settings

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
        rows = conn.execute(
            "SELECT id, name FROM brands WHERE threepl_id = %s AND (%s = '*' OR id = %s) "
            "ORDER BY name",
            (user.threepl_id, brand_scope(user), user.brand_id),
        ).fetchall()
    return [Brand(id=r[0], name=r[1]) for r in rows]


@router.get("/inventory")
def inventory(user: Viewer, settings: SettingsDep) -> list[Shelf]:
    with scoped_connection(settings.web_database_url, user) as conn:
        rows = conn.execute(
            """
            SELECT i.sku, p.description, i.brand_id, i.location, i.on_hand
            FROM inventory i JOIN products p ON p.sku = i.sku
            WHERE i.threepl_id = %s AND (%s = '*' OR i.brand_id = %s)
            ORDER BY i.sku, i.location
            """,
            (user.threepl_id, brand_scope(user), user.brand_id),
        ).fetchall()
    return [
        Shelf(sku=r[0], description=r[1], brand_id=r[2], location=r[3], on_hand=r[4]) for r in rows
    ]


@router.get("/exceptions")
def exceptions(
    user: Viewer, settings: SettingsDep, status: Literal["open", "resolved"] = "open"
) -> list[ExceptionSummary]:
    with scoped_connection(settings.web_database_url, user) as conn:
        rows = conn.execute(
            """
            SELECT exception_number, brand_id, type, status, created_at
            FROM exceptions
            WHERE threepl_id = %s AND (%s = '*' OR brand_id = %s) AND status = %s
            ORDER BY created_at DESC, exception_number DESC
            LIMIT 200
            """,
            (user.threepl_id, brand_scope(user), user.brand_id, status),
        ).fetchall()
    return [
        ExceptionSummary(
            exception_number=r[0], brand_id=r[1], type=r[2], status=r[3], created_at=r[4]
        )
        for r in rows
    ]
