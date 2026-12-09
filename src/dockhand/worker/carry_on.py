"""Carry out decisions and requests made in the operations console (Phase 5, decisions
0020 and 0021).

The console only records a person's decision; it never runs a tool or calls the model, so
a click returns at once and the web server holds no warehouse-changing user. This worker
does the rest, as the same users the command line uses:

1. An approved call that has not run yet is run, exactly as recorded, by the acting user,
   and what it did is recorded (approvals/store.py, run_approved).
2. The run paused on the request is carried on with the decision (agents/resume.py), which
   calls the model.

A decision is waiting when it was approved and has no outcome yet, or when its run's newest
checkpoint is still paused on it. Once both are done, neither is true, so nothing is ever
carried out twice. If the worker dies between the two, the next pass finds the run still
paused and carries it on.

It also writes the briefings people ask for with the console's button (decision 0021): a
request with no outcome yet is written with the briefing agent, and the outcome (the saved
briefing, or why there is none) is recorded, so each request is written once.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass

import psycopg

from dockhand.agents.common import all_tools
from dockhand.agents.resume import ResumeError, after_decision
from dockhand.approvals.store import ApprovalError, ApprovalQueue, run_approved
from dockhand.briefing.store import write_briefing
from dockhand.harness.conversation import Model
from dockhand.harness.loop import RunResult
from dockhand.harness.permissions import load_policy
from dockhand.harness.tools import RunScope
from dockhand.runs.ledger import RunLedger
from dockhand.warehouse.db import AgentConnection

logger = logging.getLogger(__name__)

# Only one worker may carry out decisions at a time. PostgreSQL advisory locks are named by
# a number; this one is Dockhand's "worker" lock.
WORKER_LOCK = 20_020

_WAITING_SQL = """
SELECT d.approval_number
FROM dockhand.approval_decisions d
JOIN dockhand.approval_requests r USING (approval_number)
LEFT JOIN dockhand.approval_outcomes o USING (approval_number)
WHERE (d.decision = 'approved' AND o.approval_number IS NULL)
   OR EXISTS (
        SELECT FROM (
            SELECT c.status, c.state ->> 'approval_number' AS waiting_on
            FROM dockhand.run_checkpoints c
            WHERE c.run_id = r.run_id
            ORDER BY c.id DESC
            LIMIT 1
        ) newest
        WHERE newest.status = 'paused' AND newest.waiting_on = d.approval_number
   )
ORDER BY d.decided_at, d.approval_number
"""


@dataclass(frozen=True)
class CarriedOut:
    approval_number: str
    outcome: str | None  # what the approved call did; None for a rejection, or if it ran before
    resumed: RunResult | None  # the run carried on; None if no run was paused on it
    error: str | None = None  # why it could not be carried out


def waiting(recorder: psycopg.Connection) -> list[str]:
    """Decisions not yet carried out, oldest first."""
    return [row[0] for row in recorder.execute(_WAITING_SQL).fetchall()]


def try_lock(recorder: psycopg.Connection) -> bool:
    """Become the only worker. The lock is released when the connection closes."""
    return recorder.execute("SELECT pg_try_advisory_lock(%s)", (WORKER_LOCK,)).fetchone()[0]


Conn = psycopg.Connection | AgentConnection


def carry_out(
    queue: ApprovalQueue,
    approval_number: str,
    model: Model,
    tools_conn: Conn,
    actor_conn: Conn,
) -> CarriedOut:
    """Carry out one decision: run the approved call if it has not run, then resume the run."""
    request = queue.get(approval_number)
    if request is None or request.decision is None:
        return CarriedOut(approval_number, None, None, "not decided")
    outcome = None
    if request.decision == "approved" and request.result is None:

        def tool_for(name: str, scope: RunScope):
            (tool,) = all_tools(tools_conn, actor_conn).bind(scope, [name])
            return tool

        try:
            outcome = run_approved(queue, request, load_policy(), tool_for)
        except ApprovalError as error:
            return CarriedOut(approval_number, None, None, str(error))
        request = queue.get(approval_number)
    try:
        resumed = after_decision(request, model, tools_conn, actor_conn, queue.conn)
    except ResumeError as error:
        return CarriedOut(approval_number, outcome, None, str(error))
    return CarriedOut(approval_number, outcome, resumed)


def carry_out_waiting(
    queue: ApprovalQueue,
    model: Model,
    tools_conn: Conn,
    actor_conn: Conn,
    report: Callable[[CarriedOut], None] = lambda done: None,
) -> list[CarriedOut]:
    """Carry out every waiting decision, oldest first. One failure never stops the rest."""
    done = []
    for number in waiting(queue.conn):
        try:
            result = carry_out(queue, number, model, tools_conn, actor_conn)
        except Exception:
            # Details go to the log only, as everywhere else (component 6)
            logger.exception("Could not carry out %s", number)
            result = CarriedOut(number, None, None, "internal error")
        report(result)
        done.append(result)
    return done


@dataclass(frozen=True)
class BriefingWritten:
    request_number: str
    briefing_number: str | None  # None if the run did not finish with a briefing
    result: str


_OPEN_BRIEFING_REQUESTS_SQL = """
SELECT r.request_number, r.threepl_id
FROM dockhand.briefing_requests r
WHERE NOT EXISTS (SELECT FROM dockhand.briefing_request_outcomes o
                  WHERE o.request_number = r.request_number)
ORDER BY r.requested_at, r.request_number
"""


def open_briefing_requests(recorder: psycopg.Connection) -> list[tuple[str, str]]:
    """Briefing requests not yet written, oldest first: (request number, 3PL)."""
    return [(row[0], row[1]) for row in recorder.execute(_OPEN_BRIEFING_REQUESTS_SQL)]


def write_requested_briefings(
    recorder: psycopg.Connection,
    model: Model,
    tools_conn: Conn,
    report: Callable[[BriefingWritten], None] = lambda done: None,
) -> list[BriefingWritten]:
    """Write every open briefing request with the briefing agent, and record each outcome."""
    done = []
    for request_number, threepl_id in open_briefing_requests(recorder):
        run_id = briefing_number = None
        try:
            result, briefing_number = write_briefing(
                threepl_id, model, tools_conn, RunLedger(recorder)
            )
            run_id = result.run_id
            text = (
                f"Saved as {briefing_number}."
                if briefing_number
                else f"Not saved: the run {result.status} ({result.stop_reason})."
            )
        except Exception:
            logger.exception("Could not write briefing request %s", request_number)
            text = "Could not write the briefing. The worker's log says why."
        recorder.execute(
            "INSERT INTO dockhand.briefing_request_outcomes "
            "(request_number, briefing_number, run_id, result) VALUES (%s, %s, %s, %s)",
            (request_number, briefing_number, run_id, text),
        )
        written = BriefingWritten(request_number, briefing_number, text)
        report(written)
        done.append(written)
    return done
