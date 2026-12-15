"""Invoices, as the brand portal shows them (decision 0022) and the MCP server returns them
(decision 0030). Staff see every brand of their 3PL; a brand user sees only their brand.

Credits are shown without the agent's reason or the approval behind them.
"""

from datetime import datetime

import psycopg
from pydantic import BaseModel

from dockhand.accounts.store import User
from dockhand.api.db import brand_scope
from dockhand.warehouse import store as warehouse_store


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
    brand_id: str
    lines: list[InvoiceLine]
    credits: list[Credit]


def invoice_summaries(
    conn: psycopg.Connection, user: User, number: str | None = None
) -> list[InvoiceSummary]:
    """The newest 100 invoices this person can see (or the one numbered)."""
    rows = warehouse_store.invoices(conn, user.threepl_id, brand_scope(user), user.brand_id, number)
    return [InvoiceSummary(**r) for r in rows]


def find_invoice(conn: psycopg.Connection, user: User, invoice_number: str) -> Invoice | None:
    """One invoice with its lines and credits, or None if this person cannot see an invoice
    by that number."""
    found = warehouse_store.invoices(
        conn, user.threepl_id, brand_scope(user), user.brand_id, invoice_number
    )
    if not found:
        return None
    row = found[0]
    credits = warehouse_store.invoice_credits(
        conn, user.threepl_id, row["brand_id"], invoice_number
    )
    lines = warehouse_store.invoice_lines(conn, invoice_number)
    credited: dict[int, int] = {}
    for c in credits:
        credited[c["line_no"]] = credited.get(c["line_no"], 0) + c["amount_cents"]
    return Invoice(
        **row,
        lines=[
            InvoiceLine(**line, credited_cents=credited.get(line["line_no"], 0)) for line in lines
        ],
        credits=[Credit(**c) for c in credits],
    )
