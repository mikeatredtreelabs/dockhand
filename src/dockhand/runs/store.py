"""The website's reads of agent runs: the audit trail, the dashboard's figures and the
budget left.

The API calls these with a connection scoped to the signed-in user's 3PL (api/db.py), so
row-level security filters every row, and each query filters by 3PL in its own WHERE too.
Runs are written by the harness, as the recorder user (runs/ledger.py, events/store.py);
nothing here writes.

Like the console's queues, the audit trail counts only runs from after the warehouse's last
reset (simulator_clock.reset_at, decision 0018). The dashboard's figures take a `since`
for the same reason; the month's spending does not, because money spent is spent.

Each function returns rows as dicts keyed by column name.
"""

from datetime import datetime
from typing import Any

import psycopg
from psycopg.rows import dict_row

Row = dict[str, Any]


def _all(conn: psycopg.Connection, query: str, params: Any) -> list[Row]:
    return conn.cursor(row_factory=dict_row).execute(query, params).fetchall()


def _one(conn: psycopg.Connection, query: str, params: Any) -> Row | None:
    return conn.cursor(row_factory=dict_row).execute(query, params).fetchone()


# --- The audit trail -------------------------------------------------------------------

_RUNS_SQL = """
SELECT run_id, min(agent) AS agent, min(subject) AS subject, min(brand_id) AS brand_id,
       min(model) AS model, count(*) AS parts,
       (array_agg(status ORDER BY part DESC))[1] AS status,
       (array_agg(stop_reason ORDER BY part DESC))[1] AS stop_reason,
       sum(turns) AS turns, sum(cost_usd) AS cost_usd,
       min(started_at) AS started_at, max(ended_at) AS ended_at
FROM dockhand.agent_runs
WHERE threepl_id = %(threepl)s AND run_id IS NOT NULL
  AND ended_at >= (SELECT reset_at FROM simulator_clock WHERE id = 1)
  AND (%(run_id)s::TEXT IS NULL OR run_id = %(run_id)s)
  AND (%(agent)s::TEXT IS NULL OR agent = %(agent)s)
GROUP BY run_id
ORDER BY max(ended_at) DESC
LIMIT 100
"""


def run_summaries(
    conn: psycopg.Connection, threepl: str, run_id: str | None = None, agent: str | None = None
) -> list[Row]:
    """The newest 100 runs (or the one with this id), each with its parts added up."""
    return _all(conn, _RUNS_SQL, {"threepl": threepl, "run_id": run_id, "agent": agent})


def run_parts(conn: psycopg.Connection, threepl: str, subject: str) -> list[Row]:
    """Every ledger row (run part) about one exception or message, oldest first."""
    return _all(
        conn,
        """
        SELECT run_id, part, agent, status, stop_reason, turns, cost_usd, ended_at
        FROM dockhand.agent_runs
        WHERE threepl_id = %s AND subject = %s
          AND ended_at >= (SELECT reset_at FROM simulator_clock WHERE id = 1)
        ORDER BY ended_at, part
        """,
        (threepl, subject),
    )


def run_events(conn: psycopg.Connection, threepl: str, run_id: str) -> list[Row]:
    """Every step of one run, in order: its audit trail."""
    return _all(
        conn,
        """
        SELECT seq, kind, at, data FROM dockhand.run_events
        WHERE run_id = %s AND threepl_id = %s
          AND at >= (SELECT reset_at FROM simulator_clock WHERE id = 1)
        ORDER BY seq
        """,
        (run_id, threepl),
    )


def final_findings(conn: psycopg.Connection, run_id: str) -> dict | None:
    """The structured findings the run's last part ended with, if any."""
    row = conn.execute(
        "SELECT data -> 'findings' FROM dockhand.run_events "
        "WHERE run_id = %s AND kind = 'run_ended' ORDER BY seq DESC LIMIT 1",
        (run_id,),
    ).fetchone()
    return row[0] if row else None


def instructions(conn: psycopg.Connection, version: str) -> Row | None:
    """The exact instructions text one version stands for (the same for every 3PL)."""
    return _one(
        conn,
        "SELECT version, agent, instructions, first_used FROM dockhand.instruction_versions "
        "WHERE version = %s",
        (version,),
    )


# --- The dashboard ---------------------------------------------------------------------


def months_with_runs(conn: psycopg.Connection, threepl: str) -> list[str]:
    """Each month ("2026-12") with a run since the last reset, newest first."""
    rows = conn.execute(
        """
        SELECT DISTINCT to_char(ended_at AT TIME ZONE 'UTC', 'YYYY-MM')
        FROM dockhand.agent_runs
        WHERE threepl_id = %s
          AND ended_at >= (SELECT reset_at FROM simulator_clock WHERE id = 1)
        ORDER BY 1 DESC
        """,
        (threepl,),
    )
    return [r[0] for r in rows]


def monthly_budget(conn: psycopg.Connection, threepl: str):
    """The 3PL's monthly AI budget in dollars, or None if it has none."""
    row = conn.execute(
        "SELECT monthly_usd FROM dockhand.ai_budgets WHERE threepl_id = %s", (threepl,)
    ).fetchone()
    return row[0] if row else None


def spent(conn: psycopg.Connection, threepl: str, start: datetime, end: datetime):
    """What every run started in [start, end) cost, before or after a reset."""
    return conn.execute(
        """
        SELECT coalesce(sum(cost_usd), 0) FROM dockhand.agent_runs
        WHERE threepl_id = %s AND started_at >= %s AND started_at < %s
        """,
        (threepl, start, end),
    ).fetchone()[0]


def budget_left(conn: psycopg.Connection, threepl: str):
    """This month's budget minus this month's spending (UTC), or None with no budget set."""
    row = conn.execute(
        """
        SELECT b.monthly_usd - coalesce((
            SELECT sum(cost_usd) FROM dockhand.agent_runs a
            WHERE a.threepl_id = b.threepl_id
              AND a.started_at >= date_trunc('month', now() AT TIME ZONE 'UTC')
                                  AT TIME ZONE 'UTC'), 0)
        FROM dockhand.ai_budgets b WHERE b.threepl_id = %s
        """,
        (threepl,),
    ).fetchone()
    return row[0] if row else None


def runs_by_agent(conn: psycopg.Connection, threepl: str, since: datetime, end: datetime):
    """Per agent: runs, stopped parts, tokens and cost for runs ended in [since, end)."""
    return _all(
        conn,
        """
        SELECT agent, count(DISTINCT coalesce(run_id, id::TEXT)) AS runs,
               count(*) FILTER (WHERE status = 'stopped') AS stopped,
               coalesce(sum(tokens), 0) AS tokens, coalesce(sum(cost_usd), 0) AS cost_usd
        FROM dockhand.agent_runs
        WHERE threepl_id = %s AND ended_at >= %s AND ended_at < %s
        GROUP BY agent
        """,
        (threepl, since, end),
    )


def held_by_agent(conn: psycopg.Connection, threepl: str, since: datetime, end: datetime):
    """Per agent: actions held for a person in [since, end), and how many were approved
    and rejected."""
    return _all(
        conn,
        """
        SELECT r.agent, count(*) AS held,
               count(*) FILTER (WHERE d.decision = 'approved') AS approved,
               count(*) FILTER (WHERE d.decision = 'rejected') AS rejected
        FROM dockhand.approval_requests r
        LEFT JOIN dockhand.approval_decisions d USING (approval_number)
        WHERE r.threepl_id = %s AND r.requested_at >= %s AND r.requested_at < %s
        GROUP BY r.agent
        """,
        (threepl, since, end),
    )


def cost_by_model(conn: psycopg.Connection, threepl: str, since: datetime, end: datetime):
    """Per model: calls, tokens and cost in [since, end), most expensive first (model
    routing, decision 0027). Calls from before routing did not record their model, so they
    take the model their run recorded in the ledger."""
    return _all(
        conn,
        """
        SELECT coalesce(e.data ->> 'model',
                        (SELECT min(a.model) FROM dockhand.agent_runs a
                         WHERE a.run_id = e.run_id),
                        'unknown') AS model,
               count(*) AS calls,
               coalesce(sum((e.data ->> 'total_tokens')::BIGINT), 0) AS tokens,
               coalesce(sum((e.data ->> 'cost_usd')::NUMERIC), 0) AS cost_usd
        FROM dockhand.run_events e
        WHERE e.threepl_id = %s AND e.kind = 'model_call' AND e.at >= %s AND e.at < %s
        GROUP BY 1 ORDER BY 4 DESC
        """,
        (threepl, since, end),
    )


def daily_cost(conn: psycopg.Connection, threepl: str, since: datetime, end: datetime):
    """What runs ended on each day (UTC) of [since, end) cost."""
    return _all(
        conn,
        """
        SELECT (ended_at AT TIME ZONE 'UTC')::DATE AS day, sum(cost_usd) AS cost_usd
        FROM dockhand.agent_runs
        WHERE threepl_id = %s AND ended_at >= %s AND ended_at < %s
        GROUP BY 1 ORDER BY 1
        """,
        (threepl, since, end),
    )


def stopped_runs(conn: psycopg.Connection, threepl: str, since: datetime, end: datetime):
    """The newest 20 run parts a limit or an error stopped in [since, end)."""
    return _all(
        conn,
        """
        SELECT run_id, agent, subject, stop_reason, ended_at
        FROM dockhand.agent_runs
        WHERE threepl_id = %s AND status = 'stopped' AND ended_at >= %s AND ended_at < %s
        ORDER BY ended_at DESC LIMIT 20
        """,
        (threepl, since, end),
    )


def events_in_order(conn: psycopg.Connection, run_id: str) -> list[tuple[str, dict]]:
    """(kind, data) for every step of one run, in order. For the approval page, which has
    already found the run through a request of the user's 3PL."""
    return conn.execute(
        "SELECT kind, data FROM dockhand.run_events WHERE run_id = %s ORDER BY seq", (run_id,)
    ).fetchall()
