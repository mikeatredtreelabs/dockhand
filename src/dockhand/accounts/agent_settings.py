"""Tenant admin: a 3PL's agent settings (Phase 5 step 4b, decision 0023).

The business's numbers for the harness, which the harness reads at the start of every run
and never decides itself:

- **Automatic actions.** Each of four actions is on or off. Off does not forbid it: the
  permission hook then holds every request for a person (harness/permissions.py).
- **The approval limit** (`auto_adjust_limit`): a stock adjustment or damage record worth
  more than this waits for a person. At most $1,000.
- **The AI budget:** the month's dollars (at most $25), and each run's dollars (at most $1)
  and turns (at most 10).

The caps are CHECK constraints in the database too, so no connection can pass them. Runs
already going keep the numbers they started with. Every change is logged in
accounts.admin_changes in the same transaction, like user changes (accounts/admin.py).
"""

from dataclasses import dataclass
from decimal import Decimal

import psycopg
from psycopg import sql

from dockhand.accounts.admin import AdminError, record
from dockhand.accounts.store import User

# The actions an admin may switch. The supervisor's routing tools stay on: holding a
# routing step for a person would stall every message. The database's policy names the
# same four (approvals/schema.sql).
ADJUSTABLE_ACTIONS = ("request_recount", "create_adjustment", "record_damage", "escalate")
LIMIT_NAME = "auto_adjust_limit"

MAX_LIMIT_CENTS = 100_000  # $1,000
MAX_MONTHLY_USD = Decimal("25.00")
MAX_RUN_USD = Decimal("1.00")
MAX_RUN_TURNS = 10


class NotSetUp(LookupError):
    """The 3PL has no AI budget, so its agents do not run (the quiet demo 3PL)."""


@dataclass(frozen=True)
class AgentSettings:
    actions: dict[str, bool]  # every adjustable action, on or off
    approval_limit_cents: int | None  # None: not set, so every such action needs a person
    monthly_usd: Decimal
    run_max_usd: Decimal
    run_max_turns: int


def load(conn: psycopg.Connection, admin: User) -> AgentSettings:
    budget = conn.execute(
        "SELECT monthly_usd, run_max_usd, run_max_turns FROM dockhand.ai_budgets "
        "WHERE threepl_id = %s",
        (admin.threepl_id,),
    ).fetchone()
    if budget is None:
        raise NotSetUp(admin.threepl_id)
    enabled = dict(
        conn.execute(
            "SELECT tool, enabled FROM dockhand.action_settings WHERE threepl_id = %s",
            (admin.threepl_id,),
        ).fetchall()
    )
    limit = conn.execute(
        "SELECT limit_cents FROM dockhand.action_limits WHERE threepl_id = %s AND name = %s",
        (admin.threepl_id, LIMIT_NAME),
    ).fetchone()
    return AgentSettings(
        actions={tool: enabled.get(tool, False) for tool in ADJUSTABLE_ACTIONS},
        approval_limit_cents=limit[0] if limit else None,
        monthly_usd=budget[0],
        run_max_usd=budget[1],
        run_max_turns=budget[2],
    )


def change(
    conn: psycopg.Connection,
    admin: User,
    *,
    actions: dict[str, bool] | None = None,
    approval_limit_cents: int | None = None,
    monthly_usd: Decimal | None = None,
    run_max_usd: Decimal | None = None,
    run_max_turns: int | None = None,
) -> AgentSettings:
    """Change any of the settings. Only what differs is written and logged."""
    _check(actions, approval_limit_cents, monthly_usd, run_max_usd, run_max_turns)
    before = load(conn, admin)
    with conn.transaction():
        for tool, on in (actions or {}).items():
            if on != before.actions[tool]:
                conn.execute(
                    "INSERT INTO dockhand.action_settings (threepl_id, tool, enabled) "
                    "VALUES (%s, %s, %s) "
                    "ON CONFLICT (threepl_id, tool) DO UPDATE SET enabled = EXCLUDED.enabled",
                    (admin.threepl_id, tool, on),
                )
                record(conn, admin, tool, "action", _on_off(before.actions[tool]), _on_off(on))
        if approval_limit_cents is not None and approval_limit_cents != before.approval_limit_cents:
            conn.execute(
                "INSERT INTO dockhand.action_limits (threepl_id, name, limit_cents) "
                "VALUES (%s, %s, %s) "
                "ON CONFLICT (threepl_id, name) DO UPDATE SET limit_cents = EXCLUDED.limit_cents",
                (admin.threepl_id, LIMIT_NAME, approval_limit_cents),
            )
            old = before.approval_limit_cents
            record(conn, admin, LIMIT_NAME, "limit",
                   _dollars(Decimal(old) / 100) if old is not None else None,
                   _dollars(Decimal(approval_limit_cents) / 100))  # fmt: skip
        budget = {
            "monthly_usd": (monthly_usd, before.monthly_usd),
            "run_max_usd": (run_max_usd, before.run_max_usd),
            "run_max_turns": (run_max_turns, before.run_max_turns),
        }
        for column, (new, old) in budget.items():
            if new is None or new == old:
                continue
            # The column name comes from the fixed dict above, never from the request
            conn.execute(
                sql.SQL("UPDATE dockhand.ai_budgets SET {} = %s WHERE threepl_id = %s").format(
                    sql.Identifier(column)
                ),
                (new, admin.threepl_id),
            )  # fmt: skip
            text = str if column == "run_max_turns" else _dollars
            record(conn, admin, column, "budget", text(old), text(new))
    return load(conn, admin)


def _check(actions, approval_limit_cents, monthly_usd, run_max_usd, run_max_turns) -> None:
    """The same rules the database enforces, checked first to give a clear message."""
    unknown = set(actions or {}) - set(ADJUSTABLE_ACTIONS)
    if unknown:
        raise AdminError(f"These actions cannot be switched here: {', '.join(sorted(unknown))}.")
    if approval_limit_cents is not None and not 0 <= approval_limit_cents <= MAX_LIMIT_CENTS:
        raise AdminError("The approval limit must be between $0 and $1,000.")
    if monthly_usd is not None and not 0 <= monthly_usd <= MAX_MONTHLY_USD:
        raise AdminError("The monthly AI budget must be between $0 and $25.")
    if run_max_usd is not None and not Decimal("0.01") <= run_max_usd <= MAX_RUN_USD:
        raise AdminError("A run's dollar limit must be between $0.01 and $1.")
    if run_max_turns is not None and not 1 <= run_max_turns <= MAX_RUN_TURNS:
        raise AdminError("A run's turn limit must be between 1 and 10.")


def _on_off(on: bool) -> str:
    return "on" if on else "off"


def _dollars(amount: Decimal) -> str:
    return f"${amount:,.2f}"
