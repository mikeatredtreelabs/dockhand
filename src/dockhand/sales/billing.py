"""Pretend billing: each 3PL's plan and monthly invoices (Phase 5 step 5, decision 0024).

No payment is ever taken. An invoice is worked out, never stored: the plan in effect on
the first of the month, times the number of warehouses, plus $1.50 for each exception
handled beyond what the plan includes. "Handled" means an agent worked it: the distinct
exception numbers in the run ledger whose runs started that month (UTC, like the AI
budget). A plan change chosen by an admin starts on the first of next month, so an invoice
never changes once its month has begun.

Everything here runs on the admin desk connection, scoped to the admin's 3PL.
"""

from dataclasses import dataclass
from datetime import date

import psycopg

from dockhand.accounts.admin import AdminError, record
from dockhand.accounts.store import User

MONTHS_SHOWN = 12


@dataclass(frozen=True)
class Plan:
    id: str
    name: str
    price_cents: int  # per warehouse
    included_exceptions: int  # per warehouse
    overage_cents: int  # per extra exception


@dataclass(frozen=True)
class Invoice:
    month: date
    plan: Plan
    warehouses: int
    handled: int
    included: int
    base_cents: int
    extra_exceptions: int
    extra_cents: int
    total_cents: int
    so_far: bool  # the current month: an estimate until it ends


@dataclass(frozen=True)
class Billing:
    plans: list[Plan]
    current: Plan
    warehouses: int
    next_month: date
    next_plan: Plan  # the same as current unless a change is waiting
    invoices: list[Invoice]  # newest first


def price(plan: Plan, warehouses: int, handled: int) -> tuple[int, int, int, int, int]:
    """Included exceptions, base price, extra exceptions, their price, and the total, in
    cents. Plain arithmetic, so it is easy to check by hand."""
    included = plan.included_exceptions * warehouses
    base = plan.price_cents * warehouses
    extra = max(0, handled - included)
    extra_cents = extra * plan.overage_cents
    return included, base, extra, extra_cents, base + extra_cents


def next_month_start(day: date) -> date:
    return date(day.year + day.month // 12, day.month % 12 + 1, 1)


def load_plans(conn: psycopg.Connection) -> list[Plan]:
    """The price plans in page order. Used by the Billing page and the public website."""
    return [
        Plan(*row)
        for row in conn.execute(
            "SELECT id, name, price_cents, included_exceptions, overage_cents "
            "FROM sales.plans ORDER BY position"
        ).fetchall()
    ]


def load(conn: psycopg.Connection, admin: User, today: date) -> Billing:
    plans = {plan.id: plan for plan in load_plans(conn)}
    rows = conn.execute(
        "SELECT effective_from, plan_id, warehouses FROM sales.subscriptions "
        "WHERE threepl_id = %s ORDER BY effective_from",
        (admin.threepl_id,),
    ).fetchall()
    if not rows:
        raise LookupError(admin.threepl_id)
    handled = dict(
        conn.execute(
            """
            SELECT date_trunc('month', started_at AT TIME ZONE 'UTC')::date,
                   count(DISTINCT subject)
            FROM dockhand.agent_runs
            WHERE threepl_id = %s AND subject LIKE 'EXC-%%'
            GROUP BY 1
            """,
            (admin.threepl_id,),
        ).fetchall()
    )

    def in_effect(month: date) -> tuple[str, int]:
        plan_id, warehouses = rows[0][1], rows[0][2]
        for effective_from, row_plan, row_warehouses in rows:
            if effective_from <= month:
                plan_id, warehouses = row_plan, row_warehouses
        return plan_id, warehouses

    this_month = today.replace(day=1)
    invoices = []
    month = rows[0][0]
    while month <= this_month:
        plan_id, warehouses = in_effect(month)
        plan = plans[plan_id]
        count = handled.get(month, 0)
        included, base, extra, extra_cents, total = price(plan, warehouses, count)
        invoices.append(
            Invoice(month, plan, warehouses, count, included, base, extra, extra_cents, total,
                    so_far=month == this_month)
        )  # fmt: skip
        month = next_month_start(month)
    current_id, warehouses = in_effect(this_month)
    following = next_month_start(this_month)
    next_id, _ = in_effect(following)
    return Billing(
        plans=list(plans.values()),
        current=plans[current_id],
        warehouses=warehouses,
        next_month=following,
        next_plan=plans[next_id],
        invoices=list(reversed(invoices))[:MONTHS_SHOWN],
    )


def choose_plan(conn: psycopg.Connection, admin: User, plan_id: str, today: date) -> Billing:
    """Choose the plan from the first of next month. The number of warehouses stays as
    agreed with Dockhand. Logged in the change log; no payment is involved."""
    before = load(conn, admin, today)
    chosen = next((p for p in before.plans if p.id == plan_id), None)
    if chosen is None:
        raise AdminError("No such plan.")
    if chosen == before.next_plan:
        return before
    with conn.transaction():
        conn.execute(
            "INSERT INTO sales.subscriptions (threepl_id, effective_from, plan_id, warehouses) "
            "VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (threepl_id, effective_from) DO UPDATE SET plan_id = EXCLUDED.plan_id",
            (admin.threepl_id, before.next_month, plan_id, before.warehouses),
        )
        record(conn, admin, "plan", "plan", before.next_plan.name,
               f"{chosen.name} from {before.next_month.isoformat()}")  # fmt: skip
    return load(conn, admin, today)
