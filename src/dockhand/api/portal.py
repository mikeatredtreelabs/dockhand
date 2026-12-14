"""The brand portal: a brand's own stock, orders and invoices (Phase 5 step 3a,
decision 0022).

Only brand users (use_brand_portal) get in, and every query is for the signed-in user's
3PL and brand. As everywhere, two walls: each WHERE filters by them, and row-level security
filters again from the scope set on the connection (api/db.py). The SQL lives in the store
modules (warehouse/store.py, messages/store.py); this file turns their rows into answers.
The customer's name on an order is never read: the web user is not granted that column.
"""

from datetime import datetime
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints

from dockhand.accounts.store import User
from dockhand.api.auth import requires
from dockhand.api.db import scoped_connection
from dockhand.api.settings import Settings, get_settings
from dockhand.messages import store as messages_store
from dockhand.warehouse import store as warehouse_store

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
        rows = warehouse_store.brand_stock(conn, threepl, brand)
    products: dict[str, ProductStock] = {}
    for r in rows:
        new = ProductStock(sku=r["sku"], description=r["description"], on_hand=0, shelves=[])
        product = products.setdefault(r["sku"], new)
        if r["location"] is not None:
            product.shelves.append(ShelfStock(location=r["location"], on_hand=r["on_hand"]))
            product.on_hand += r["on_hand"]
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
        rows = warehouse_store.brand_orders(conn, threepl, brand, status)
    return [OrderSummary(**r) for r in rows]


@router.get("/orders/{order_number}")
def order(order_number: str, user: BrandUser, settings: SettingsDep) -> Order:
    threepl, brand = _brand(user)
    with scoped_connection(settings.web_database_url, user) as conn:
        row = warehouse_store.brand_order(conn, threepl, brand, order_number)
        if row is None:
            raise HTTPException(status_code=404, detail="No such order.")
        lines = warehouse_store.order_lines(conn, order_number)
    return Order(
        **row,
        units=sum(line["qty"] for line in lines),
        lines=[OrderLine(**line) for line in lines],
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


def _invoice_summaries(
    conn: psycopg.Connection, threepl: str, brand: str, number: str | None = None
) -> list[InvoiceSummary]:
    return [
        InvoiceSummary(**r) for r in warehouse_store.brand_invoices(conn, threepl, brand, number)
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
        credits = warehouse_store.invoice_credits(conn, threepl, brand, invoice_number)
        lines = warehouse_store.invoice_lines(conn, invoice_number)
    credited: dict[int, int] = {}
    for c in credits:
        credited[c["line_no"]] = credited.get(c["line_no"], 0) + c["amount_cents"]
    return Invoice(
        **found[0].model_dump(),
        lines=[
            InvoiceLine(**line, credited_cents=credited.get(line["line_no"], 0)) for line in lines
        ],
        credits=[Credit(**c) for c in credits],
    )


# --- Questions (step 3b) -------------------------------------------------------------
#
# A brand user's question becomes a message, added as the question desk (dockhand_portal).
# The worker routes it through the supervisor like a brand's email (decision 0022), brand
# support drafts a reply, and a person at the 3PL approves it in the console. Where each
# question stands (waiting, being_answered, with_team, answered) is worked out in
# messages/store.py.

MAX_WAITING = 3  # questions not yet answered or passed on, per brand
MAX_PER_DAY = 10  # questions per brand in a day; the database enforces this one too
MAX_QUESTION_CHARS = 1000
_OPEN = ("waiting", "being_answered")  # counted against MAX_WAITING


class Question(BaseModel):
    message_number: str
    body: str
    source: str  # "portal", or "simulator" for a brand email
    asked_by: str | None
    asked_at: datetime
    status: Literal["waiting", "being_answered", "with_team", "answered"]
    reply: str | None
    replied_at: datetime | None


class Questions(BaseModel):
    questions: list[Question]
    waiting: int
    asked_today: int
    max_waiting: int = MAX_WAITING
    max_per_day: int = MAX_PER_DAY
    can_ask: bool
    why_not: str | None


class Ask(BaseModel):
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def _questions(conn: psycopg.Connection, threepl: str, brand: str) -> list[Question]:
    return [Question(**r) for r in messages_store.brand_questions(conn, threepl, brand)]


# No check of the 3PL's AI budget here: a brand user may not read it. With the month's
# budget used up, the supervisor's run stops before any model call and the question goes
# to a person (harness/budgets.py), so asking costs nothing then.
def _why_not(waiting: int, asked_today: int) -> str | None:
    if waiting >= MAX_WAITING:
        return (
            f"You have {waiting} questions waiting for an answer. Ask again once one is answered."
        )
    if asked_today >= MAX_PER_DAY:
        return f"You have asked {MAX_PER_DAY} questions in the last day. Try again tomorrow."
    return None


@router.get("/questions")
def questions(user: BrandUser, settings: SettingsDep) -> Questions:
    threepl, brand = _brand(user)
    with scoped_connection(settings.web_database_url, user) as conn:
        found = _questions(conn, threepl, brand)
        asked_today = messages_store.asked_today(conn, threepl, brand)
    waiting = sum(1 for q in found if q.source == "portal" and q.status in _OPEN)
    why_not = _why_not(waiting, asked_today)
    return Questions(
        questions=found,
        waiting=waiting,
        asked_today=asked_today,
        can_ask=why_not is None,
        why_not=why_not,
    )


@router.post("/questions", status_code=202)
def ask(body: Ask, user: BrandUser, settings: SettingsDep) -> Question:
    """Ask the 3PL a question. Refused (409) over the limits."""
    threepl, brand = _brand(user)
    text = body.body
    if len(text) > MAX_QUESTION_CHARS:
        raise HTTPException(
            status_code=422, detail=f"Keep a question under {MAX_QUESTION_CHARS} characters."
        )
    with scoped_connection(settings.portal_database_url, user, read_only=False) as desk:
        messages_store.lock_brand_questions(desk, threepl, brand)
        with scoped_connection(settings.web_database_url, user) as conn:
            found = _questions(conn, threepl, brand)
            asked_today = messages_store.asked_today(conn, threepl, brand)
            waiting = sum(1 for q in found if q.source == "portal" and q.status in _OPEN)
        why_not = _why_not(waiting, asked_today)
        if why_not:
            raise HTTPException(status_code=409, detail=why_not)
        row = messages_store.add_question(
            desk, threepl, brand, text, f"{user.name} ({user.user_number})"
        )
    return Question(
        message_number=row[0],
        body=text,
        source="portal",
        asked_by=f"{user.name} ({user.user_number})",
        asked_at=row[1],
        status="waiting",
        reply=None,
        replied_at=None,
    )
