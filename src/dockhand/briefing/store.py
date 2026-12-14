"""Writing a briefing and saving it.

`write_briefing` runs the briefing agent on one 3PL and, if the run finished with an
answer, saves it in dockhand.briefings as the recorder user: the model's text, its
findings, and the figures code counted (taken from the tools' results in the run's own
conversation, so they are exactly the numbers the model was given). A run a limit stopped
is recorded in the ledger like any run, but no briefing is saved.
"""

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

from dockhand.agents.briefing import BRIEFING, TOOL_NAMES
from dockhand.agents.common import run_warehouse_agent
from dockhand.harness.loop import Model, RunResult, ToolResult
from dockhand.harness.routing import ModelRouter
from dockhand.runs.ledger import RunLedger
from dockhand.tenancy import ensure_tenancy
from dockhand.warehouse.db import AgentConnection

SCHEMA_FILE = Path(__file__).with_name("schema.sql")


def reset_briefings(conn: psycopg.Connection) -> None:
    """Drop and recreate the briefings table. Setup, so it runs as the development user.
    Needs the dockhand schema (the run ledger's reset)."""
    with conn.transaction():
        ensure_tenancy(conn)
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class SavedBriefing:
    briefing_number: str
    run_id: str
    body: str
    figures: dict[str, Any]
    findings: dict[str, Any] | None
    written_at: datetime


def write_briefing(
    threepl_id: str,
    model: Model | ModelRouter,
    tools_conn: psycopg.Connection | AgentConnection,
    ledger: RunLedger | None = None,
) -> tuple[RunResult, str | None]:
    """Run the briefing agent and save a finished briefing. Returns the run and the saved
    briefing's number (None if the run did not finish, or there is no ledger to save with)."""
    result = run_warehouse_agent(BRIEFING, threepl_id, model, tools_conn, ledger=ledger)
    if ledger is None or result.status != "completed" or not result.answer:
        return result, None
    return result, save_briefing(ledger.conn, threepl_id, result)


def figures_from(result: RunResult) -> dict[str, Any]:
    """Each briefing tool's last successful result in the run, as the data it returned."""
    figures: dict[str, Any] = {}
    for entry in result.conversation:
        if isinstance(entry, ToolResult) and entry.tool in TOOL_NAMES and not entry.is_error:
            try:
                figures[entry.tool] = json.loads(entry.output)
            except json.JSONDecodeError:
                continue  # a refusal is plain text, not figures
    return figures


def save_briefing(recorder: psycopg.Connection, threepl_id: str, result: RunResult) -> str:
    with recorder.transaction():
        return recorder.execute(
            """
            INSERT INTO dockhand.briefings (threepl_id, run_id, body, figures, findings)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING briefing_number
            """,
            (
                threepl_id,
                result.run_id,
                result.answer,
                json.dumps(figures_from(result)),
                json.dumps(result.findings) if result.findings is not None else None,
            ),
        ).fetchone()[0]


def list_briefings(
    recorder: psycopg.Connection, threepl_id: str, limit: int = 10
) -> list[SavedBriefing]:
    """The 3PL's saved briefings, newest first."""
    rows = recorder.execute(
        """
        SELECT briefing_number, run_id, body, figures, findings, written_at
        FROM dockhand.briefings
        WHERE threepl_id = %s
        ORDER BY written_at DESC, briefing_number DESC
        LIMIT %s
        """,
        (threepl_id, limit),
    ).fetchall()
    return [SavedBriefing(*row) for row in rows]


# --- For the operations console (api/insights.py) ------------------------------------
#
# Read as the data desk (dockhand_web) on a connection scoped to the user's 3PL, counting
# only briefings from after the warehouse's last reset. A request is added as the decision
# desk (dockhand_approver); the worker writes the briefing and records the outcome.


def recent_briefings(conn: psycopg.Connection, threepl_id: str) -> list[dict[str, Any]]:
    """The 3PL's newest 50 briefings since the last reset."""
    return (
        conn.cursor(row_factory=dict_row)
        .execute(
            """
            SELECT briefing_number, run_id, body, written_at FROM dockhand.briefings
            WHERE threepl_id = %s
              AND written_at >= (SELECT reset_at FROM simulator_clock WHERE id = 1)
            ORDER BY written_at DESC LIMIT 50
            """,
            (threepl_id,),
        )
        .fetchall()
    )


def get_briefing(
    conn: psycopg.Connection, threepl_id: str, briefing_number: str
) -> dict[str, Any] | None:
    return (
        conn.cursor(row_factory=dict_row)
        .execute(
            """
            SELECT briefing_number, run_id, body, figures, findings, written_at
            FROM dockhand.briefings
            WHERE briefing_number = %s AND threepl_id = %s
              AND written_at >= (SELECT reset_at FROM simulator_clock WHERE id = 1)
            """,
            (briefing_number, threepl_id),
        )
        .fetchone()
    )


def latest_request(conn: psycopg.Connection, threepl_id: str) -> dict[str, Any] | None:
    """The 3PL's newest briefing request, with the worker's outcome if it has one."""
    return (
        conn.cursor(row_factory=dict_row)
        .execute(
            """
            SELECT r.request_number, r.requested_by, r.requested_at, o.result,
                   o.briefing_number
            FROM dockhand.briefing_requests r
            LEFT JOIN dockhand.briefing_request_outcomes o USING (request_number)
            WHERE r.threepl_id = %s
            ORDER BY r.requested_at DESC, r.request_number DESC
            LIMIT 1
            """,
            (threepl_id,),
        )
        .fetchone()
    )


def add_request(
    conn: psycopg.Connection, threepl_id: str, requested_by: str
) -> dict[str, Any] | None:
    """Ask the worker for a briefing, unless one is still being written. Returns the new
    request, or None if one is open. Two clicks at once wait for each other on a lock held
    until the transaction ends, so the second sees the first; the insert policy refuses a
    second open request too."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (threepl_id,))
    open_request = conn.execute(
        """
        SELECT 1 FROM dockhand.briefing_requests r
        WHERE r.threepl_id = %s
          AND NOT EXISTS (SELECT FROM dockhand.briefing_request_outcomes o
                          WHERE o.request_number = r.request_number)
        """,
        (threepl_id,),
    ).fetchone()
    if open_request:
        return None
    return (
        conn.cursor(row_factory=dict_row)
        .execute(
            "INSERT INTO dockhand.briefing_requests (threepl_id, requested_by) "
            "VALUES (%s, %s) RETURNING request_number, requested_by, requested_at",
            (threepl_id, requested_by),
        )
        .fetchone()
    )
