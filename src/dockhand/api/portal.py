"""The brand portal: a brand's own stock, orders and invoices (Phase 5 step 3a,
decision 0022).

Only brand users (use_brand_portal) get in, and every query is for the signed-in user's
3PL and brand. As everywhere, two walls: each WHERE filters by them, and row-level security
filters again from the scope set on the connection (api/db.py). The customer's name on an
order is never read: the web user is not granted that column.
"""

from datetime import datetime
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from dockhand.accounts.store import User
from dockhand.api.auth import requires
from dockhand.api.db import scoped_connection
from dockhand.api.settings import Settings, get_settings

router = APIRouter(prefix="/api/portal")

BrandUser = Annotated[User, Depends(requires("use_brand_portal"))]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def _brand(user: User) -> tuple[str, str]:
    """The user's 3PL and brand. A brand user without a brand sees nothing."""
    if not user.brand_id:
        raise HTTPException(status_code=403, detail="Your login has no brand.")
    return user.threepl_id, user.brand_id


# --- Stock ---------------------------------------------------------------------------


class ShelfStock(BaseModel):
    location: str
    on_hand: int


class ProductStock(BaseModel):
    sku: str
    description: str
    on_hand: int
    shelves: list[ShelfStock]


@router.get("/stock")
def stock(user: BrandUser, settings: SettingsDep) -> list[ProductStock]:
    threepl, brand = _brand(user)
    with scoped_connection(settings.web_database_url, user) as conn:
        rows = conn.execute(
            """
            SELECT p.sku, p.description, i.location, i.on_hand
            FROM products p LEFT JOIN inventory i ON i.sku = p.sku
            WHERE p.threepl_id = %s AND p.brand_id = %s
            ORDER BY p.sku, i.location
            """,
            (threepl, brand),
        ).fetchall()
    products: dict[str, ProductStock] = {}
    for sku, description, location, on_hand in rows:
        product = products.setdefault(
            sku, ProductStock(sku=sku, description=description, on_hand=0, shelves=[])
        )
        if location is not None:
            product.shelves.append(ShelfStock(location=location, on_hand=on_hand))
            product.on_hand += on_hand
    return list(products.values())


# --- Orders --------------------------------------------------------------------------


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
    carrier: str | None
    tracking_number: str | None
    lines: list[OrderLine]


@router.get("/orders")
def orders(
    user: BrandUser,
    settings: SettingsDep,
    status: Literal["open", "held", "shipped"] | None = None,
) -> list[OrderSummary]:
    """The brand's newest 200 orders, optionally of one status."""
    threepl, brand = _brand(user)
    with scoped_connection(settings.web_database_url, user) as conn:
        rows = conn.execute(
            """
            SELECT o.order_number, o.ship_to_city, o.created_at, o.ship_by, o.status,
                   o.shipped_at, o.delivered_at, coalesce(sum(l.qty), 0)
            FROM orders o LEFT JOIN order_lines l ON l.order_number = o.order_number
            WHERE o.threepl_id = %s AND o.brand_id = %s
              AND (%s::TEXT IS NULL OR o.status = %s)
            GROUP BY o.order_number
            ORDER BY o.created_at DESC, o.order_number DESC
            LIMIT 200
            """,
            (threepl, brand, status, status),
        ).fetchall()
    return [
        OrderSummary(
            order_number=r[0],
            ship_to_city=r[1],
            created_at=r[2],
            ship_by=r[3],
            status=r[4],
            shipped_at=r[5],
            delivered_at=r[6],
            units=r[7],
        )
        for r in rows
    ]


@router.get("/orders/{order_number}")
def order(order_number: str, user: BrandUser, settings: SettingsDep) -> Order:
    threepl, brand = _brand(user)
    with scoped_connection(settings.web_database_url, user) as conn:
        row = conn.execute(
            """
            SELECT order_number, ship_to_city, created_at, ship_by, status, shipped_at,
                   delivered_at, carrier, tracking_number
            FROM orders WHERE order_number = %s AND threepl_id = %s AND brand_id = %s
            """,
            (order_number, threepl, brand),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="No such order.")
        lines = conn.execute(
            """
            SELECT l.sku, p.description, l.qty
            FROM order_lines l JOIN products p ON p.sku = l.sku
            WHERE l.order_number = %s ORDER BY l.sku
            """,
            (order_number,),
        ).fetchall()
    return Order(
        order_number=row[0],
        ship_to_city=row[1],
        created_at=row[2],
        ship_by=row[3],
        status=row[4],
        shipped_at=row[5],
        delivered_at=row[6],
        carrier=row[7],
        tracking_number=row[8],
        units=sum(line[2] for line in lines),
        lines=[OrderLine(sku=s, description=d, qty=q) for s, d, q in lines],
    )


# --- Invoices ------------------------------------------------------------------------


class InvoiceSummary(BaseModel):
    invoice_number: str
    period_start: datetime
    period_end: datetime
    issued_at: datetime
    total_cents: int
    credited_cents: int


class InvoiceLine(BaseModel):
    line_no: int
    charge_type: str
    qty: int
    rate_cents: int
    amount_cents: int
    credited_cents: int


class Credit(BaseModel):
    credit_number: str
    line_no: int
    amount_cents: int
    created_at: datetime


class Invoice(InvoiceSummary):
    lines: list[InvoiceLine]
    credits: list[Credit]


_INVOICES_SQL = """
SELECT i.invoice_number, i.period_start, i.period_end, i.issued_at,
       (SELECT coalesce(sum(amount_cents), 0) FROM invoice_lines l
        WHERE l.invoice_number = i.invoice_number),
       (SELECT coalesce(sum(amount_cents), 0) FROM credits c
        WHERE c.invoice_number = i.invoice_number AND c.brand_id = i.brand_id)
FROM invoices i
WHERE i.threepl_id = %(threepl)s AND i.brand_id = %(brand)s
  AND (%(number)s::TEXT IS NULL OR i.invoice_number = %(number)s)
ORDER BY i.issued_at DESC, i.invoice_number DESC
LIMIT 100
"""


def _invoice_summaries(
    conn: psycopg.Connection, threepl: str, brand: str, number: str | None = None
) -> list[InvoiceSummary]:
    rows = conn.execute(
        _INVOICES_SQL, {"threepl": threepl, "brand": brand, "number": number}
    ).fetchall()
    return [
        InvoiceSummary(
            invoice_number=r[0],
            period_start=r[1],
            period_end=r[2],
            issued_at=r[3],
            total_cents=r[4],
            credited_cents=r[5],
        )
        for r in rows
    ]


@router.get("/invoices")
def invoices(user: BrandUser, settings: SettingsDep) -> list[InvoiceSummary]:
    threepl, brand = _brand(user)
    with scoped_connection(settings.web_database_url, user) as conn:
        return _invoice_summaries(conn, threepl, brand)


@router.get("/invoices/{invoice_number}")
def invoice(invoice_number: str, user: BrandUser, settings: SettingsDep) -> Invoice:
    threepl, brand = _brand(user)
    with scoped_connection(settings.web_database_url, user) as conn:
        found = _invoice_summaries(conn, threepl, brand, invoice_number)
        if not found:
            raise HTTPException(status_code=404, detail="No such invoice.")
        credits = conn.execute(
            """
            SELECT credit_number, line_no, amount_cents, created_at FROM credits
            WHERE invoice_number = %s AND threepl_id = %s AND brand_id = %s
            ORDER BY created_at, credit_number
            """,
            (invoice_number, threepl, brand),
        ).fetchall()
        lines = conn.execute(
            """
            SELECT line_no, charge_type, qty, rate_cents, amount_cents FROM invoice_lines
            WHERE invoice_number = %s ORDER BY line_no
            """,
            (invoice_number,),
        ).fetchall()
    credited: dict[int, int] = {}
    for _, line_no, amount, _ in credits:
        credited[line_no] = credited.get(line_no, 0) + amount
    return Invoice(
        **found[0].model_dump(),
        lines=[
            InvoiceLine(
                line_no=n,
                charge_type=t,
                qty=q,
                rate_cents=r,
                amount_cents=a,
                credited_cents=credited.get(n, 0),
            )
            for n, t, q, r, a in lines
        ],
        credits=[
            Credit(credit_number=c[0], line_no=c[1], amount_cents=c[2], created_at=c[3])
            for c in credits
        ],
    )
