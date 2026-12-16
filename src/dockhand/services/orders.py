"""Orders, as the brand portal shows them (decision 0022) and the MCP server returns them
(decision 0030). Staff see every brand of their 3PL; a brand user sees only their brand.

The customer's name is never read: the web user is not granted that column.
"""

from datetime import datetime

import psycopg
from pydantic import BaseModel

from dockhand.accounts.store import User
from dockhand.api.db import brand_scope
from dockhand.warehouse import store as warehouse_store


class OrderSummary(BaseModel):
    order_number: str
    ship_to_city: str
    created_at: datetime
    ship_by: datetime
    status: str
    shipped_at: datetime | None
    delivered_at: datetime | None
    units: int


class OrderLine(BaseModel):
    sku: str
    description: str
    qty: int


class Order(OrderSummary):
    brand_id: str
    carrier: str | None
    tracking_number: str | None
    lines: list[OrderLine]


def find_order(conn: psycopg.Connection, user: User, order_number: str) -> Order | None:
    """One order with its lines, or None if this person cannot see an order by that number."""
    row = warehouse_store.order(
        conn, user.threepl_id, brand_scope(user), user.brand_id, order_number
    )
    if row is None:
        return None
    lines = warehouse_store.order_lines(conn, order_number)
    return Order(
        **row,
        units=sum(line["qty"] for line in lines),
        lines=[OrderLine(**line) for line in lines],
    )
