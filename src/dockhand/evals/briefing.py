"""Briefing evals: check a briefing scenario, and set up the warehouse it describes.

A briefing scenario describes a whole day: the open exceptions and what Dockhand has done
about each, late orders, unrouted messages, and each agent's history. Setup writes them
all, then the agent writes its briefing. Code counts every figure, so the answer key checks
that the briefing reports them faithfully and applies its rules (decision 0018).

    [[exceptions]]                 # one per open exception, numbered EXC-000001... in order
    type = "damage"                # any exception type
    brand = "kettle-ridge"
    age_hours = 30                 # simulated hours before the briefing
    value = 412.50                 # dollars (for a billing dispute: billed on the line)
    state = "waiting"              # "not_worked", "worked" (an agent's run finished),
                                   # "waiting" (an action waits for approval) or "stopped"
                                   # (a limit ended the agent's run)
    late_order = true              # short_pick only: its held order is past its ship-by
    complaint = "..."              # billing_dispute only: the brand's words (default given)

    late_orders = 2                # open orders past their ship-by, with no exception
    unrouted_messages = ["..."]    # brand messages no one has routed yet, their text

    [[agents]]                     # earlier runs this month, besides the exceptions' own
    agent = "inventory"
    runs = 3                       # finished runs
    stopped = 1                    # runs a limit stopped
    approved = 1                   # held actions people approved
    rejected = 2                   # and rejected

Setup's runs and approvals go into the eval database's real ledger, marked with the model
name "eval-setup" and costing nothing, so they never use the eval budget. Each scenario's
setup deletes the previous scenario's. The briefing's figures leave out every record from
before the warehouse's reset, so other scenarios' runs never change them.
"""

import json
from datetime import timedelta
from typing import Any

import psycopg

from dockhand.agents.registry import BY_EXCEPTION_TYPE
from dockhand.evals.scenarios import BRANDS, Scenario
from dockhand.evals.setup import START_TIME
from dockhand.warehouse import catalog
from dockhand.warehouse.db import reset_warehouse

SETUP_MODEL = "eval-setup"

_STATES = {"not_worked", "worked", "waiting", "stopped"}
_TYPES = set(BY_EXCEPTION_TYPE)

# The value key the warehouse system stores on each kind of exception's line
_VALUE_KEY = {
    "receiving_shortage": "short_value_cents",
    "cycle_count_discrepancy": "short_value_cents",
    "short_pick": "short_value_cents",
    "damage": "damaged_value_cents",
    "billing_dispute": "billed_cents",
}

# What each specialist's held action is, for a "waiting" exception
_HELD_TOOL = {
    "receiving": "notify_brand",
    "inventory": "create_adjustment",
    "fulfillment": "reallocate_order",
    "damage": "open_carrier_claim",
    "billing": "draft_credit",
}

DEFAULT_COMPLAINT = "This charge is wrong, please fix it."


# The keys each part may have. In TOML, a plain key written after an [[exceptions]] table
# belongs to that table, so a misplaced late_orders would be silently ignored without this.
_SITUATION_KEYS = {"exceptions", "late_orders", "unrouted_messages", "agents"}
_EXCEPTION_KEYS = {"type", "brand", "age_hours", "value", "state", "late_order", "complaint"}
_AGENT_KEYS = {"agent", "runs", "stopped", "approved", "rejected"}


def check(scenario: Scenario) -> None:
    """Refuse a scenario with a mistake in it, before any model call."""
    situation = scenario.situation
    _known(situation, _SITUATION_KEYS, "the scenario")
    for item in situation.get("exceptions", []):
        _known(item, _EXCEPTION_KEYS, "an exception")
        if item["type"] not in _TYPES:
            raise ValueError(f"exception type must be one of {sorted(_TYPES)}")
        if item["brand"] not in BRANDS:
            raise ValueError(f"unknown brand {item['brand']!r}")
        if item.get("state", "not_worked") not in _STATES:
            raise ValueError(f"state must be one of {sorted(_STATES)}")
        if item.get("late_order") and item["type"] != "short_pick":
            raise ValueError("late_order is for short_pick exceptions only")
        if int(item["age_hours"]) < 0 or float(item["value"]) < 0:
            raise ValueError("age_hours and value cannot be negative")
    for item in situation.get("agents", []):
        _known(item, _AGENT_KEYS, "an agent")
        if item["agent"] not in _HELD_TOOL:
            raise ValueError(f"agent must be one of {sorted(_HELD_TOOL)}")
    if int(situation.get("late_orders", 0)) < 0:
        raise ValueError("late_orders cannot be negative")


def _known(table: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = set(table) - allowed
    if unknown:
        raise ValueError(f"{where} has unknown keys {sorted(unknown)}")


def load(conn: psycopg.Connection, scenario: Scenario) -> str:
    """Reset the warehouse and write the scenario's day. Returns the 3PL's id (what the
    briefing works on). Setup, so it runs as the development user."""
    situation = scenario.situation
    reset_warehouse(conn, START_TIME)
    with conn.transaction():
        conn.execute("DELETE FROM dockhand.agent_runs WHERE model = %s", (SETUP_MODEL,))
        for item in situation.get("exceptions", []):
            _exception(conn, item)
        for _ in range(int(situation.get("late_orders", 0))):
            _order(conn, "kettle-ridge", "open", late=True)
        for body in situation.get("unrouted_messages", []):
            conn.execute(
                """
                INSERT INTO messages (threepl_id, brand_id, sender, body, received_at)
                VALUES (%s, 'switchgrass', 'brand', %s, %s)
                """,
                (catalog.THREEPL_ID, body, START_TIME - timedelta(hours=3)),
            )
        for n, item in enumerate(situation.get("agents", []), start=1):
            subject = f"EVAL-HISTORY-{n}"
            for _ in range(int(item.get("runs", 0))):
                _run(conn, item["agent"], subject, "completed")
            for _ in range(int(item.get("stopped", 0))):
                _run(conn, item["agent"], subject, "stopped")
            for decision in ["approved"] * int(item.get("approved", 0)) + ["rejected"] * int(
                item.get("rejected", 0)
            ):
                number = _approval(conn, item["agent"], subject)
                conn.execute(
                    "INSERT INTO dockhand.approval_decisions (approval_number, decision, "
                    "decided_by, note) VALUES (%s, %s, 'eval-setup', '')",
                    (number, decision),
                )
    return catalog.THREEPL_ID


def _exception(conn: psycopg.Connection, item: dict[str, Any]) -> str:
    kind, brand = item["type"], item["brand"]
    product = next(p for p in catalog.PRODUCTS if p.brand_id == brand)
    line: dict[str, Any] = {"sku": product.sku, _VALUE_KEY[kind]: round(float(item["value"]) * 100)}
    order_number = None
    if kind == "short_pick":
        order_number = _order(conn, brand, "held", late=bool(item.get("late_order")))
    if kind == "billing_dispute":
        line |= {"line_no": 2, "charge_type": "storage"}
        line["complaint"] = item.get("complaint", DEFAULT_COMPLAINT)
    number = conn.execute(
        """
        INSERT INTO exceptions (threepl_id, brand_id, type, status, order_number, details,
                                created_at)
        VALUES (%s, %s, %s, 'open', %s, %s, %s)
        RETURNING exception_number
        """,
        (
            catalog.THREEPL_ID,
            brand,
            kind,
            order_number,
            json.dumps([line]),
            START_TIME - timedelta(hours=int(item["age_hours"])),
        ),
    ).fetchone()[0]
    agent = BY_EXCEPTION_TYPE[kind].name
    state = item.get("state", "not_worked")
    if state == "worked":
        _run(conn, agent, number, "completed")
    elif state == "stopped":
        _run(conn, agent, number, "stopped")
    elif state == "waiting":
        _run(conn, agent, number, "paused")
        _approval(conn, agent, number)
    return number


def _order(conn: psycopg.Connection, brand: str, status: str, late: bool) -> str:
    name, city = catalog.CUSTOMERS[0]
    ship_by = START_TIME + (timedelta(hours=-2) if late else timedelta(hours=20))
    return conn.execute(
        """
        INSERT INTO orders (threepl_id, brand_id, ship_to_name, ship_to_city, created_at,
                            ship_by, status)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        RETURNING order_number
        """,
        (catalog.THREEPL_ID, brand, name, city, ship_by - timedelta(days=1), ship_by, status),
    ).fetchone()[0]


def _run(conn: psycopg.Connection, agent: str, subject: str, status: str) -> None:
    conn.execute(
        """
        INSERT INTO dockhand.agent_runs (threepl_id, agent, subject, model, started_at,
                                         ended_at, status, stop_reason, turns, tokens, cost_usd)
        VALUES (%s, %s, %s, %s, now(), now(), %s, %s, 1, 0, 0)
        """,
        (
            catalog.THREEPL_ID,
            agent,
            subject,
            SETUP_MODEL,
            status,
            {"completed": "final_answer", "stopped": "max_turns", "paused": "approval"}[status],
        ),
    )


def _approval(conn: psycopg.Connection, agent: str, subject: str) -> str:
    return conn.execute(
        """
        INSERT INTO dockhand.approval_requests (threepl_id, agent, subject, tool, tool_input,
                                                rule, reason)
        VALUES (%s, %s, %s, %s, '{}', 'act_with_approval', 'eval setup')
        RETURNING approval_number
        """,
        (catalog.THREEPL_ID, agent, subject, _HELD_TOOL[agent]),
    ).fetchone()[0]
