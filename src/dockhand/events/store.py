"""Save each event of a run as it happens, and read events back for traces and reports.

The tables are in the "dockhand" schema (runs/schema.sql), written and read by the
`dockhand_recorder` user, which can add rows and read them but never change or delete
them: the event stream is append-only, like the run ledger and the approval queue.
"""

import functools
import json
from dataclasses import dataclass
from datetime import datetime

import psycopg
from psycopg.types.json import Jsonb

from dockhand.harness.events import Event, Sink

# Dates and other values JSON has no type for are saved as text
_dumps = functools.partial(json.dumps, default=str)


class EventStore:
    """The event tables, through the recorder user's connection."""

    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    def sink(self, threepl_id: str, brand_id: str | None) -> Sink:
        """A sink for one run's stream: saves each event with the run's 3PL and brand."""

        def save(event: Event) -> None:
            self.conn.execute(
                """
                INSERT INTO dockhand.run_events (run_id, seq, threepl_id, brand_id, kind, at,
                                                 data)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    event.run_id,
                    event.seq,
                    threepl_id,
                    brand_id,
                    event.kind,
                    event.at,
                    Jsonb(event.data, dumps=_dumps),
                ),
            )

        return save

    def save_instructions(self, version: str, agent: str, instructions: str) -> None:
        """Keep the text of one version of an agent's instructions, once."""
        self.conn.execute(
            """
            INSERT INTO dockhand.instruction_versions (version, agent, instructions)
            VALUES (%s, %s, %s)
            ON CONFLICT (version) DO NOTHING
            """,
            (version, agent, instructions),
        )

    def events(self, run_id: str) -> list[Event]:
        """Every event of one run, in order."""
        rows = self.conn.execute(
            "SELECT run_id, seq, kind, at, data FROM dockhand.run_events "
            "WHERE run_id = %s ORDER BY seq",
            (run_id,),
        ).fetchall()
        return [Event(*row) for row in rows]

    def instructions(self, version: str) -> str | None:
        row = self.conn.execute(
            "SELECT instructions FROM dockhand.instruction_versions WHERE version = %s",
            (version,),
        ).fetchone()
        return row[0] if row else None

    def recent_runs(self, threepl_id: str, limit: int = 10) -> list[tuple]:
        """The latest run parts: run id, part, when, agent, subject, how it ended, turns,
        cost. A run that paused for a person has a row per part (component 9)."""
        return self.conn.execute(
            """
            SELECT run_id, part, started_at, agent, subject, status, stop_reason, turns, cost_usd
            FROM dockhand.agent_runs
            WHERE threepl_id = %s
            ORDER BY started_at DESC
            LIMIT %s
            """,
            (threepl_id, limit),
        ).fetchall()

    def costs(self, threepl_id: str, start: datetime, end: datetime) -> list["AgentCosts"]:
        """What each agent's runs used between two times, and what people decided about the
        actions it asked for. A run that paused counts once, with all its parts' costs."""
        runs = self.conn.execute(
            """
            SELECT agent, count(DISTINCT coalesce(run_id, id::text)),
                   coalesce(sum(tokens), 0), coalesce(sum(cost_usd), 0),
                   count(*) FILTER (WHERE status = 'stopped')
            FROM dockhand.agent_runs
            WHERE threepl_id = %s AND started_at >= %s AND started_at < %s
            GROUP BY agent
            """,
            (threepl_id, start, end),
        ).fetchall()
        approvals = self.conn.execute(
            """
            SELECT r.agent, count(*),
                   count(*) FILTER (WHERE d.decision = 'approved'),
                   count(*) FILTER (WHERE d.decision = 'rejected')
            FROM dockhand.approval_requests r
            LEFT JOIN dockhand.approval_decisions d USING (approval_number)
            WHERE r.threepl_id = %s AND r.requested_at >= %s AND r.requested_at < %s
            GROUP BY r.agent
            """,
            (threepl_id, start, end),
        ).fetchall()
        held = {agent: (n, ok, no) for agent, n, ok, no in approvals}
        report = []
        for agent, count, tokens, cost, stopped in runs:
            requested, approved, rejected = held.get(agent, (0, 0, 0))
            report.append(
                AgentCosts(
                    agent, count, int(tokens), float(cost), stopped, requested, approved, rejected
                )
            )
        return sorted(report, key=lambda row: row.cost_usd, reverse=True)


@dataclass(frozen=True)
class AgentCosts:
    """One agent's line in the cost report."""

    agent: str
    runs: int
    tokens: int
    cost_usd: float  # API-equivalent
    stopped: int  # runs a limit or failure ended, handed to a person
    held: int  # actions held for a person's approval
    approved: int
    rejected: int  # a person overrode the agent

    @property
    def override_rate(self) -> float | None:
        """Of the held actions people decided, the share they rejected."""
        decided = self.approved + self.rejected
        return self.rejected / decided if decided else None
