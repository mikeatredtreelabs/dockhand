"""Demo requests and setting up a 3PL from one (Phase 5 step 5, decision 0024).

There is no self-service sign-up. A visitor fills in "request a demo" on the website
(api/demo_requests.py adds it, as the public request desk). The owner lists the requests
and, for one they accept, sets up a 3PL from the command line (python -m dockhand.sales).
These are setup steps and run as the development database user.
"""

import re
import secrets
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import psycopg

from dockhand.accounts.passwords import hash_password
from dockhand.accounts.store import normalize_email
from dockhand.harness.budgets import RunLimits
from dockhand.tenancy import ensure_tenancy
from dockhand.warehouse import catalog

SCHEMA_FILE = Path(__file__).with_name("schema.sql")

# A new 3PL starts cautious: a small budget, every action asks a person, the demo's limit
NEW_MONTHLY_USD = 5.00
NEW_LIMIT_CENTS = 20_000
THREEPL_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


@dataclass(frozen=True)
class DemoRequest:
    request_number: str
    name: str
    email: str
    company: str
    warehouses: int
    message: str
    requested_at: datetime
    handled_at: datetime | None
    threepl_id: str | None


def first_of_month(day: date) -> date:
    return day.replace(day=1)


def reset_sales(conn: psycopg.Connection, today: date) -> None:
    """Drop and recreate the sales schema. The demo 3PLs get the Starter plan for one
    warehouse, from two months before today's month, so the Billing page has history."""
    start = first_of_month(today)
    for _ in range(2):
        start = first_of_month(date.fromordinal(start.toordinal() - 1))
    with conn.transaction():
        ensure_tenancy(conn)
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        for threepl_id in (catalog.THREEPL_ID, catalog.OTHER_THREEPL_ID):
            conn.execute(
                "INSERT INTO sales.subscriptions (threepl_id, effective_from, plan_id, "
                "warehouses) VALUES (%s, %s, 'starter', 1)",
                (threepl_id, start),
            )


def list_requests(conn: psycopg.Connection) -> list[DemoRequest]:
    rows = conn.execute(
        "SELECT request_number, name, email, company, warehouses, message, requested_at, "
        "handled_at, threepl_id FROM sales.demo_requests ORDER BY requested_at DESC"
    ).fetchall()
    return [DemoRequest(*row) for row in rows]


def set_up_threepl(
    conn: psycopg.Connection, request_number: str, threepl_id: str, today: date
) -> tuple[str, str]:
    """Create a 3PL from a demo request, with its first admin. Returns the admin's user
    number and temporary password, which is shown once and never stored.

    The new 3PL gets a $5 monthly AI budget with the demo's run limits, every agent action
    switched off (so each one asks a person), a $200 approval limit, and the Starter plan
    for the requested number of warehouses from this month. Its admin must choose their own
    password at first sign-in. It has no brands or warehouse activity yet.
    """
    if not THREEPL_ID.match(threepl_id) or len(threepl_id) > 40:
        raise ValueError("Use lowercase letters, digits and dashes for the 3PL id.")
    with conn.transaction():
        found = conn.execute(
            "SELECT name, email, company, warehouses, handled_at FROM sales.demo_requests "
            "WHERE request_number = %s FOR UPDATE",
            (request_number,),
        ).fetchone()
        if found is None:
            raise ValueError(f"No demo request {request_number}.")
        name, email, company, warehouses, handled_at = found
        if handled_at is not None:
            raise ValueError(f"{request_number} has already been set up.")
        try:
            conn.execute(
                "INSERT INTO warehouse.threepls (id, name) VALUES (%s, %s)", (threepl_id, company)
            )
        except psycopg.errors.UniqueViolation:
            raise ValueError(f"A 3PL called {threepl_id} already exists.") from None
        limits = RunLimits()
        conn.execute(
            "INSERT INTO dockhand.ai_budgets (threepl_id, monthly_usd, run_max_turns, "
            "run_max_tokens, run_max_usd, run_max_seconds) VALUES (%s, %s, %s, %s, %s, %s)",
            (threepl_id, NEW_MONTHLY_USD, limits.max_turns, limits.max_tokens,
             limits.max_cost_usd, limits.max_seconds),
        )  # fmt: skip
        conn.execute(
            "INSERT INTO dockhand.action_limits (threepl_id, name, limit_cents) "
            "VALUES (%s, 'auto_adjust_limit', %s)",
            (threepl_id, NEW_LIMIT_CENTS),
        )
        conn.execute(
            "INSERT INTO sales.subscriptions (threepl_id, effective_from, plan_id, warehouses) "
            "VALUES (%s, %s, 'starter', %s)",
            (threepl_id, first_of_month(today), warehouses),
        )
        password = secrets.token_urlsafe(12)
        try:
            user_number = conn.execute(
                "INSERT INTO accounts.users (email, name, password_hash, threepl_id, role, "
                "must_change_password) VALUES (%s, %s, %s, %s, 'admin', true) "
                "RETURNING user_number",
                (normalize_email(email), name, hash_password(password), threepl_id),
            ).fetchone()[0]
        except psycopg.errors.UniqueViolation:
            raise ValueError(f"{email} already has a Dockhand login.") from None
        conn.execute(
            "UPDATE sales.demo_requests SET handled_at = now(), threepl_id = %s "
            "WHERE request_number = %s",
            (threepl_id, request_number),
        )
    return user_number, password


def add_demo_request(
    conn: psycopg.Connection, name: str, email: str, company: str, warehouses: int, message: str
) -> None:
    """Save a "request a demo" form, as the public request desk (api/demo_requests.py).
    Over the insert policy's limit of 30 an hour it raises InsufficientPrivilege; a value
    the table's checks refuse raises CheckViolation."""
    conn.execute(
        "INSERT INTO sales.demo_requests (name, email, company, warehouses, message) "
        "VALUES (%s, %s, %s, %s, %s)",
        (name, email, company, warehouses, message),
    )
