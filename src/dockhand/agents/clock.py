"""The warehouse's date and time, told to every agent when its run starts.

A model has no clock of its own. Asked about a deadline ("claims must be filed within 9
days of delivery"), it compares the record's dates with whatever date it believes is today,
which comes from outside the warehouse: Claude Code tells it the computer's date. When the
warehouse's clock and the computer's disagree, every deadline comes out wrong. The damage
evals showed it: their trucks arrive on 1 December of simulated time, and from 10 December
of real time the agent refused claims because "the 9-day window has closed".

So the harness states the time, from the warehouse's own clock, as a fact in the task: the
system of record decides what "today" is, never the model. For the demo the warehouse is
the simulator, whose clock is `simulator_clock.sim_time`; with no clock row the real time is
used. A real warehouse connector, later, would supply the warehouse system's own clock.
"""

from datetime import UTC, datetime

import psycopg

from dockhand.warehouse.db import AgentConnection


def warehouse_now(conn: psycopg.Connection | AgentConnection | None) -> datetime:
    """The warehouse's current time: the simulator's clock, or the real time without one
    (or without a connection, in tests that run an agent with no database)."""
    if conn is None:
        return datetime.now(UTC)
    row = conn.execute("SELECT sim_time FROM simulator_clock WHERE id = 1").fetchone()
    return row[0] if row else datetime.now(UTC)


def describe_time(now: datetime) -> str:
    """The sentence added to every task, for example:

    "When this run started, the warehouse's date and time was Tuesday 2026-12-01 14:00 UTC.
    Use it, not your own sense of today's date, for every date and deadline."

    The weekday is there because some rules count business days.
    """
    at = now.astimezone(UTC).strftime("%A %Y-%m-%d %H:%M UTC")
    return (
        f"\n\nWhen this run started, the warehouse's date and time was {at}. Use it, not "
        "your own sense of today's date, for every date and deadline."
    )


def with_warehouse_time(task: str, conn: psycopg.Connection | AgentConnection | None) -> str:
    """The task with the warehouse's date and time added at the end."""
    return task + describe_time(warehouse_now(conn))
