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
