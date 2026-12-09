"""The operations briefing agent's tools: get_open_exceptions and get_metrics (decision 0018).

The briefing is a daily summary for a 3PL's operations team: what is open, what waits for
a person, and how the agents and the AI budget are doing. Code does every count and sum
here; the model only explains them. So a number in a briefing is never the model's
arithmetic, and the same records always give the same numbers.

Both tools only read, as the read-only `dockhand_agent` user, and take no input from the
model: the 3PL comes from the run's scope. A briefing covers a whole 3PL, so a run scoped
to one brand is refused (a brand's user must never see other brands' numbers).

What they never return: any text a brand, floor staff or the model wrote. Not a message
body, not a billing dispute's complaint, not a drafted reply, a brief or a reason. The
agent user cannot read most of those columns at all (the grants in the schema files), and
the queries here pick only numbers, numbers' labels and record numbers. So nothing a brand
writes can reach the briefing, or steer it.

Two clocks:
- Warehouse times (when an exception was raised, an order's ship-by, a message's arrival)
  are the simulator's: ages are measured from its clock's simulated time.
- Dockhand's records (runs, approvals, routes) are real time. The warehouse can be reset,
  and its numbers then start again at EXC-000001, so records from before the last reset
  (simulator_clock.reset_at) are about a different warehouse and are left out. The AI
  budget is the exception: money spent is spent, so it counts the whole calendar month.
"""

from datetime import UTC, datetime
from typing import Any

import psycopg

from dockhand.harness.tools import RunScope, ToolSpec
from dockhand.tools.warehouse import temporary_failures
from dockhand.warehouse.db import AgentConnection

Conn = psycopg.Connection | AgentConnection

NOT_WHOLE_3PL = "Not run: the briefing covers a whole 3PL, and this run is scoped to one brand."

# How many exceptions the briefing lists by name; the rest are only counted
ATTENTION_LIMIT = 5

# What each kind of exception's value means
VALUE_MEANS = (
    "Value is the cost of the units short or damaged; for a billing dispute, the amount "
    "billed on the disputed line (the credit, if any, may be less)."
)

# The open exceptions, each with its value and what Dockhand has done about it. The value
# adds up the numbers the warehouse system stored on each line: short_value_cents
# (receiving, cycle count, short pick), damaged_value_cents (damage) or billed_cents
# (billing dispute). Only those keys are read: a dispute's line also holds the brand's own
# words, which never leave the database.
OPEN_EXCEPTIONS = """
SELECT e.exception_number, e.type, e.brand_id, e.created_at,
       (SELECT coalesce(sum(coalesce((line ->> 'short_value_cents')::BIGINT,
                                     (line ->> 'damaged_value_cents')::BIGINT,
                                     (line ->> 'billed_cents')::BIGINT, 0)), 0)
          FROM jsonb_array_elements(e.details) AS line) AS value_cents,
       EXISTS (SELECT 1 FROM dockhand.approval_requests r
                WHERE r.threepl_id = e.threepl_id AND r.subject = e.exception_number
                  AND r.requested_at >= %(since_reset)s
                  AND NOT EXISTS (SELECT 1 FROM dockhand.approval_decisions d
                                   WHERE d.approval_number = r.approval_number))
           AS waiting_approval,
       (SELECT a.status FROM dockhand.agent_runs a
         WHERE a.threepl_id = e.threepl_id AND a.subject = e.exception_number
           AND a.started_at >= %(since_reset)s
         ORDER BY a.ended_at DESC, a.id DESC
         LIMIT 1) AS last_run_status,
       (o.status <> 'shipped' AND o.ship_by < %(as_of)s) AS order_late
FROM exceptions e
LEFT JOIN orders o ON o.order_number = e.order_number
WHERE e.threepl_id = %(threepl)s AND e.status = 'open' AND e.created_at <= %(as_of)s
ORDER BY e.created_at, e.exception_number
"""

# Each agent's runs since `since`. A run that paused has one row per part: it counts once,
# with every part's cost, and its status is its newest part's.
AGENT_RUNS = """
WITH runs AS (
    SELECT coalesce(run_id, id::TEXT) AS run, min(agent) AS agent, sum(cost_usd) AS cost,
           (array_agg(status ORDER BY part DESC))[1] AS status
    FROM dockhand.agent_runs
    WHERE threepl_id = %s AND started_at >= %s
    GROUP BY 1
)
SELECT agent, count(*), coalesce(sum(cost), 0),
       count(*) FILTER (WHERE status = 'completed'),
       count(*) FILTER (WHERE status = 'stopped'),
       count(*) FILTER (WHERE status = 'paused')
FROM runs
GROUP BY agent
ORDER BY agent
"""

# Each agent's actions held for a person since `since`, and what people decided
AGENT_APPROVALS = """
SELECT r.agent, count(*),
       count(*) FILTER (WHERE d.decision = 'approved'),
       count(*) FILTER (WHERE d.decision = 'rejected'),
       count(*) FILTER (WHERE d.decision IS NULL)
FROM dockhand.approval_requests r
LEFT JOIN dockhand.approval_decisions d USING (approval_number)
WHERE r.threepl_id = %s AND r.requested_at >= %s
GROUP BY r.agent
"""


def briefing_tools(conn: Conn) -> list[ToolSpec]:
    """The briefing agent's tools, reading through `conn` (the read-only agent user)."""

    def get_open_exceptions(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        if scope.brand_id is not None:
            return NOT_WHOLE_3PL
        return open_exceptions(conn, scope.threepl_id)

    def get_metrics(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        if scope.brand_id is not None:
            return NOT_WHOLE_3PL
        return metrics(conn, scope.threepl_id)

    return [
        ToolSpec(
            "get_open_exceptions",
            "Every open exception of the 3PL, counted by code: how many, by what Dockhand has "
            "done (not yet worked, worked by an agent, waiting for a person), by type and by "
            "brand, with their value and age; the ones that need a person first, in order; "
            "orders past their ship-by time; and messages not yet routed. Takes no input.",
            [],
            temporary_failures(conn, get_open_exceptions),
        ),
        ToolSpec(
            "get_metrics",
            "How the agents are doing, counted by code: each agent's runs, how many a limit "
            "stopped, their cost, the actions they held for a person and what people "
            "decided; the actions waiting for approval; and the month's AI budget. Takes no "
            "input.",
            [],
            temporary_failures(conn, get_metrics),
        ),
    ]


def _clock(conn: Conn) -> tuple[datetime, datetime]:
    """The simulated time now, and the real time the warehouse was last reset."""
    row = conn.execute("SELECT sim_time, reset_at FROM simulator_clock WHERE id = 1").fetchone()
    if row is None:
        raise LookupError("The warehouse has no clock: it has not been set up.")
    return row[0], row[1]


def open_exceptions(conn: Conn, threepl_id: str) -> dict[str, Any]:
    """The 3PL's open work, counted: the get_open_exceptions tool's result."""
    as_of, reset_at = _clock(conn)
    rows = conn.execute(
        OPEN_EXCEPTIONS, {"since_reset": reset_at, "as_of": as_of, "threepl": threepl_id}
    ).fetchall()

    exceptions = []
    for number, kind, brand, created_at, value_cents, waiting, last_run, late in rows:
        if waiting:
            state, why = "waiting_for_person", "an action waits for a person's approval"
        elif last_run in ("stopped", "paused"):
            # stopped: a limit or failure ended the run and handed it to a person. paused
            # with nothing pending: the run could not carry on after the decision.
            state, why = "waiting_for_person", "an agent's run ended and handed it to a person"
        elif last_run == "completed":
            state, why = "worked_by_agent", "an agent proposed a resolution"
        else:
            state = "not_yet_worked"
            why = (
                "not yet worked, and its order is past its ship-by time"
                if late
                else "not yet worked"
            )
        exceptions.append(
            {
                "exception_number": number,
                "type": kind,
                "brand": brand,
                "age_hours": _hours(as_of - created_at),
                "value_cents": int(value_cents),
                "state": state,
                "why": why,
                "order_late": bool(late),
            }
        )

    states = ["not_yet_worked", "worked_by_agent", "waiting_for_person"]
    return {
        "as_of": f"{as_of:%Y-%m-%d %H:%M} UTC (simulated time)",
        "open_exceptions": len(exceptions),
        "by_state": {s: sum(e["state"] == s for e in exceptions) for s in states},
        "by_type": _grouped(exceptions, "type"),
        "by_brand": _grouped(exceptions, "brand"),
        "needs_attention": [
            {
                "exception_number": e["exception_number"],
                "type": e["type"],
                "brand": e["brand"],
                "age_hours": e["age_hours"],
                "value": _dollars(e["value_cents"]),
                "why": e["why"],
            }
            for e in _attention_order(exceptions)[:ATTENTION_LIMIT]
        ],
        "value_means": VALUE_MEANS,
        "orders": _orders(conn, threepl_id, as_of),
        "messages": _messages(conn, threepl_id, as_of),
    }


def _attention_order(exceptions: list[dict]) -> list[dict]:
    """The exceptions a person should look at, first things first:

    1. Waiting for a person (an approval, or a run that handed it back), oldest first.
    2. Not yet worked, with its order past its ship-by time, oldest first.
    3. Not yet worked, highest value first.

    One worked by an agent is left out: an agent has proposed what to do.
    """
    waiting = [e for e in exceptions if e["state"] == "waiting_for_person"]
    late = [e for e in exceptions if e["state"] == "not_yet_worked" and e["order_late"]]
    rest = [e for e in exceptions if e["state"] == "not_yet_worked" and not e["order_late"]]
    by_age = sorted(waiting, key=lambda e: -e["age_hours"])
    by_age += sorted(late, key=lambda e: -e["age_hours"])
    # Sorted is stable, so equal values stay oldest first (the rows' order)
    return by_age + sorted(rest, key=lambda e: -e["value_cents"])


def _grouped(exceptions: list[dict], key: str) -> list[dict]:
    """Count, total value and oldest age per type (or per brand), in name order."""
    groups: dict[str, list[dict]] = {}
    for e in exceptions:
        groups.setdefault(e[key], []).append(e)
    return [
        {
            key: name,
            "open": len(group),
            "value": _dollars(sum(e["value_cents"] for e in group)),
            "oldest_hours": max(e["age_hours"] for e in group),
        }
        for name, group in sorted(groups.items())
    ]


def _orders(conn: Conn, threepl_id: str, as_of: datetime) -> dict[str, int]:
    row = conn.execute(
        """
        SELECT count(*) FILTER (WHERE ship_by < %s),
               count(*) FILTER (WHERE status = 'held')
        FROM orders
        WHERE threepl_id = %s AND status IN ('open', 'held') AND created_at <= %s
        """,
        (as_of, threepl_id, as_of),
    ).fetchone()
    return {"past_ship_by": row[0], "held": row[1]}


def _messages(conn: Conn, threepl_id: str, as_of: datetime) -> dict[str, Any]:
    """Messages not yet routed, and those handed to a person. Routes and escalations are
    emptied when the warehouse is reset, so they are all about today's messages."""
    unrouted = conn.execute(
        """
        SELECT count(*), min(m.received_at)
        FROM messages m
        WHERE m.threepl_id = %s AND m.received_at <= %s
          AND NOT EXISTS (SELECT 1 FROM dockhand.message_routes r
                           WHERE r.message_number = m.message_number)
        """,
        (threepl_id, as_of),
    ).fetchone()
    routed_to_person = conn.execute(
        "SELECT count(*) FROM dockhand.message_routes WHERE threepl_id = %s AND outcome = 'person'",
        (threepl_id,),
    ).fetchone()[0]
    escalated = conn.execute(
        "SELECT count(*) FROM dockhand.escalations WHERE threepl_id = %s", (threepl_id,)
    ).fetchone()[0]
    return {
        "not_yet_routed": unrouted[0],
        "oldest_not_routed_hours": _hours(as_of - unrouted[1]) if unrouted[1] else None,
        "routed_to_person": routed_to_person,
        "escalated_by_brand_support": escalated,
    }


def metrics(conn: Conn, threepl_id: str, now: datetime | None = None) -> dict[str, Any]:
    """How the agents and the budget are doing: the get_metrics tool's result."""
    now = now or datetime.now(UTC)
    _, reset_at = _clock(conn)
    month_start = now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    since = max(month_start, reset_at)

    held = {
        agent: (requested, approved, rejected, pending)
        for agent, requested, approved, rejected, pending in conn.execute(
            AGENT_APPROVALS, (threepl_id, since)
        )
    }
    agents = []
    for agent, runs, cost, completed, stopped, paused in conn.execute(
        AGENT_RUNS, (threepl_id, since)
    ).fetchall():
        requested, approved, rejected, pending = held.pop(agent, (0, 0, 0, 0))
        agents.append(
            _agent_line(
                agent,
                runs,
                cost,
                completed,
                stopped,
                paused,
                requested,
                approved,
                rejected,
                pending,
            )  # fmt: skip
        )
    # An agent with requests but no runs in the period (its run started just before it)
    for agent, (requested, approved, rejected, pending) in sorted(held.items()):
        agents.append(_agent_line(agent, 0, 0, 0, 0, 0, requested, approved, rejected, pending))

    waiting = conn.execute(
        """
        SELECT count(*), min(r.requested_at)
        FROM dockhand.approval_requests r
        WHERE r.threepl_id = %s AND r.requested_at >= %s
          AND NOT EXISTS (SELECT 1 FROM dockhand.approval_decisions d
                           WHERE d.approval_number = r.approval_number)
        """,
        (threepl_id, reset_at),
    ).fetchone()

    budget = conn.execute(
        "SELECT monthly_usd FROM dockhand.ai_budgets WHERE threepl_id = %s", (threepl_id,)
    ).fetchone()
    spent = conn.execute(
        "SELECT coalesce(sum(cost_usd), 0) FROM dockhand.agent_runs "
        "WHERE threepl_id = %s AND started_at >= %s",
        (threepl_id, month_start),
    ).fetchone()[0]
    monthly = float(budget[0]) if budget else 0.0
    return {
        "period": (
            f"{since:%Y-%m-%d %H:%M} to {now:%Y-%m-%d %H:%M} UTC, real time: since the start "
            "of the month, or since the warehouse was last reset if that is later"
        ),
        "agents": agents,
        "approvals_waiting": {
            "count": waiting[0],
            "oldest_wait_hours": _hours(now - waiting[1]) if waiting[1] else None,
        },
        "budget": {
            "monthly": _dollars(round(monthly * 100)),
            "spent_this_month": _dollars(round(float(spent) * 100)),
            "remaining": _dollars(max(0, round((monthly - float(spent)) * 100))),
            "used_pct": round(float(spent) / monthly * 100) if monthly else None,
            "note": "API-equivalent dollars: what the runs would cost with an API key",
        },
    }


def _agent_line(
    agent: str,
    runs: int,
    cost: Any,
    completed: int,
    stopped: int,
    paused: int,
    requested: int,
    approved: int,
    rejected: int,
    pending: int,
) -> dict[str, Any]:
    decided = approved + rejected
    return {
        "agent": agent,
        "runs": runs,
        "completed": completed,
        "stopped_by_a_limit": stopped,
        "paused_for_a_person": paused,
        "cost": _dollars(round(float(cost) * 100)),
        "actions_held": requested,
        "approved": approved,
        "rejected": rejected,
        "pending": pending,
        # Of the held actions people decided, the share they rejected
        "override_rate_pct": round(rejected / decided * 100) if decided else None,
    }


def _hours(span) -> int:
    return max(0, int(span.total_seconds() // 3600))


def _dollars(cents: int) -> str:
    return f"${cents / 100:,.2f}"
