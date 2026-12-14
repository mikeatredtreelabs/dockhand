"""Each 3PL's action settings, and the approval queue (component 7).

The settings are the business's numbers for the policy file: which actions a 3PL has
switched on, and its dollar limits. The harness reads them; it never decides them.

The approval queue holds tool calls the permission hook held for a person. The flow:

1. During a run, the hook holds a call and `ApprovalQueue.requester(...)` saves it: the
   exact tool and input, the value the harness measured, the rule and the reason. The
   agent is told the request number and finishes its proposal. Nothing has changed.
2. Later, a person approves or rejects it (`python -m dockhand.approvals`). `approve`
   records the decision first, then runs exactly the recorded call through the same tool
   code, with the run's own scope, and records what happened.

Requests, decisions and outcomes are only ever added, never edited or deleted, by the
`dockhand_recorder` user. Until component 9 (Phase 4), an approved call runs on its own:
the agent's run has already ended, so the agent does not see the outcome.
"""

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from dockhand.harness.conversation import Tool, ToolCall
from dockhand.harness.events import EventStream
from dockhand.harness.permissions import Decision, Policy, RequestApproval, Settings
from dockhand.harness.tools import RunScope
from dockhand.tenancy import ensure_tenancy

SCHEMA_FILE = Path(__file__).with_name("schema.sql")

logger = logging.getLogger(__name__)


def reset_approvals(conn: psycopg.Connection, settings: dict[str, Settings]) -> None:
    """Drop and recreate the settings and approval tables, then set each 3PL's settings.

    Setup, so it runs as the development user. Deletes every request and decision.
    """
    with conn.transaction():
        ensure_tenancy(conn)
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        for threepl_id, own in settings.items():
            for tool in sorted(own.enabled_actions):
                conn.execute(
                    "INSERT INTO dockhand.action_settings (threepl_id, tool, enabled) "
                    "VALUES (%s, %s, true)",
                    (threepl_id, tool),
                )
            for name, cents in sorted(own.limits_cents.items()):
                conn.execute(
                    "INSERT INTO dockhand.action_limits (threepl_id, name, limit_cents) "
                    "VALUES (%s, %s, %s)",
                    (threepl_id, name, cents),
                )


def load_settings(conn: psycopg.Connection, threepl_id: str) -> Settings:
    """One 3PL's settings. A 3PL with none has every action off."""
    enabled = conn.execute(
        "SELECT tool FROM dockhand.action_settings WHERE threepl_id = %s AND enabled",
        (threepl_id,),
    ).fetchall()
    limits = conn.execute(
        "SELECT name, limit_cents FROM dockhand.action_limits WHERE threepl_id = %s",
        (threepl_id,),
    ).fetchall()
    return Settings(frozenset(tool for (tool,) in enabled), dict(limits))


@dataclass(frozen=True)
class ApprovalRequest:
    """One held call, with its decision and outcome once they exist."""

    approval_number: str
    threepl_id: str
    brand_id: str | None
    agent: str
    subject: str
    tool: str
    tool_input: dict[str, Any]
    value_cents: int | None
    rule: str
    reason: str
    requested_at: datetime
    decision: str | None = None  # None while pending
    decided_by: str | None = None
    note: str | None = None
    result: str | None = None  # what the approved call did
    run_id: str | None = None  # the run that asked, which is paused on it (component 9)

    @property
    def status(self) -> str:
        return self.decision or "pending"


class ApprovalError(Exception):
    """A request that cannot be decided: unknown, already decided, or no longer allowed."""


class ApprovalQueue:
    """The approval tables, through the recorder user's connection."""

    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    def requester(
        self,
        threepl_id: str,
        brand_id: str | None,
        agent: str,
        subject: str,
        events: EventStream | None = None,
    ) -> RequestApproval:
        """The permission hook's callback for one run: save a held call, return its number.

        events: the run's event stream. The request records the run's id, and an
        approval_requested event records the request number (component 8).
        """

        def request(call: ToolCall, decision: Decision) -> str:
            number = self.conn.execute(
                """
                INSERT INTO dockhand.approval_requests
                    (threepl_id, brand_id, agent, run_id, subject, tool, tool_input,
                     value_cents, rule, reason)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING approval_number
                """,
                (
                    threepl_id,
                    brand_id,
                    agent,
                    events.run_id if events else None,
                    subject,
                    call.tool,
                    Jsonb(call.input),
                    decision.value_cents,
                    decision.rule,
                    decision.reason,
                ),
            ).fetchone()[0]
            if events:
                events.emit("approval_requested", approval_number=number, tool=call.tool)
            return number

        return request

    def get(self, approval_number: str) -> ApprovalRequest | None:
        rows = self._select(approval_number=approval_number)
        return rows[0] if rows else None

    def list_requests(self, threepl_id: str | None = None) -> list[ApprovalRequest]:
        """Every request, newest first, for one 3PL or all."""
        return self._select(threepl_id=threepl_id)

    def for_subject(self, subject: str) -> list[ApprovalRequest]:
        return self._select(subject=subject)

    def decide(self, approval_number: str, decision: str, decided_by: str, note: str) -> None:
        """Record a decision. A second decision on the same request is refused."""
        try:
            self.conn.execute(
                """
                INSERT INTO dockhand.approval_decisions
                    (approval_number, decision, decided_by, note)
                VALUES (%s, %s, %s, %s)
                """,
                (approval_number, decision, decided_by, note),
            )
        except psycopg.errors.UniqueViolation as error:
            raise ApprovalError(f"{approval_number} has already been decided.") from error

    def record_outcome(self, approval_number: str, result: str) -> None:
        self.conn.execute(
            "INSERT INTO dockhand.approval_outcomes (approval_number, result) VALUES (%s, %s)",
            (approval_number, result),
        )

    def _select(
        self,
        approval_number: str | None = None,
        threepl_id: str | None = None,
        subject: str | None = None,
    ) -> list[ApprovalRequest]:
        """Requests matching every filter given (a filter left as None matches all)."""
        rows = self.conn.execute(
            """
            SELECT r.approval_number, r.threepl_id, r.brand_id, r.agent, r.subject, r.tool,
                   r.tool_input, r.value_cents, r.rule, r.reason, r.requested_at,
                   d.decision, d.decided_by, d.note, o.result, r.run_id
            FROM dockhand.approval_requests r
            LEFT JOIN dockhand.approval_decisions d USING (approval_number)
            LEFT JOIN dockhand.approval_outcomes o USING (approval_number)
            WHERE (%s::text IS NULL OR r.approval_number = %s)
              AND (%s::text IS NULL OR r.threepl_id = %s)
              AND (%s::text IS NULL OR r.subject = %s)
            ORDER BY r.requested_at DESC, r.approval_number DESC
            """,
            (approval_number, approval_number, threepl_id, threepl_id, subject, subject),
        ).fetchall()
        return [ApprovalRequest(*row) for row in rows]


# Builds the tool a request names, bound to the request's own scope
ToolFor = Callable[[str, RunScope], Tool]


def approve(
    queue: ApprovalQueue,
    approval_number: str,
    decided_by: str,
    note: str,
    policy: Policy,
    tool_for: ToolFor,
) -> str:
    """Approve a held call and run exactly it. Returns what the tool said.

    The decision is recorded before the call runs, so a call never runs without a recorded
    approval, and a second approval of the same request is refused by the database. Used by
    the command line; the console records only the decision, and the worker runs the call
    (run_approved, decision 0020).
    """
    request = _pending(queue, approval_number)
    still_allowed(policy, request.tool)
    queue.decide(approval_number, "approved", decided_by, note)
    return run_approved(queue, queue.get(approval_number), policy, tool_for)


def still_allowed(policy: Policy, tool: str) -> None:
    """Refuse a call the policy no longer lets agents make (it changed since the hold)."""
    rule = policy.rules.get(tool)
    if rule is None or rule.tier == "forbidden":
        raise ApprovalError(f"The policy no longer lets agents use '{tool}'.")


def run_approved(
    queue: ApprovalQueue, request: ApprovalRequest, policy: Policy, tool_for: ToolFor
) -> str:
    """Run an approved call that has not run yet, and record what happened.

    The call runs through the tool system (its input is checked again) with the original
    run's 3PL, brand and exception (or message), and the tool's own checks run against the
    warehouse as it is now, so an approval given hours later cannot apply a correction a
    newer count has overtaken. If the policy changed since the decision so that the tool is
    no longer allowed, nothing runs and the outcome says so.
    """
    if request.decision != "approved":
        raise ApprovalError(f"{request.approval_number} has not been approved.")
    if request.result is not None:
        raise ApprovalError(f"{request.approval_number} has already run.")
    try:
        still_allowed(policy, request.tool)
    except ApprovalError:
        result = f"The policy no longer lets agents use '{request.tool}'. Nothing ran."
        queue.record_outcome(request.approval_number, result)
        return result
    try:
        result = tool_for(request.tool, request_scope(request)).run(request.tool_input)
    except Exception:
        # The person sees a plain message; the details go to the log, as in component 6
        logger.exception("Approved call %s failed", request.approval_number)
        result = "The approved action failed with an internal error. Nothing was changed."
    queue.record_outcome(request.approval_number, result)
    return result


def request_scope(request: ApprovalRequest) -> RunScope:
    """The scope an approved call runs with: the original run's 3PL, brand and subject, and
    the approval. A run works one exception, or (brand support) one brand's message; the
    subject's number says which, since the two kinds of number never look alike."""
    if request.subject.startswith("MSG-"):
        return RunScope(
            request.threepl_id,
            request.brand_id,
            message_number=request.subject,
            approval_number=request.approval_number,
        )
    return RunScope(
        request.threepl_id,
        request.brand_id,
        exception_number=request.subject,
        approval_number=request.approval_number,
    )


def reject(queue: ApprovalQueue, approval_number: str, decided_by: str, note: str) -> None:
    """Reject a held call. Nothing runs."""
    _pending(queue, approval_number)
    queue.decide(approval_number, "rejected", decided_by, note)


def _pending(queue: ApprovalQueue, approval_number: str) -> ApprovalRequest:
    request = queue.get(approval_number)
    if request is None:
        raise ApprovalError(f"No approval request {approval_number} was found.")
    if request.decision is not None:
        raise ApprovalError(f"{approval_number} was already {request.decision}.")
    return request


def describe_input(tool_input: dict[str, Any]) -> str:
    return json.dumps(tool_input, sort_keys=True)


# --- For the operations console (api/console.py) -------------------------------------
#
# The console reads requests as the data desk (dockhand_web), on a connection scoped to the
# user's 3PL, and records a decision as the decision desk (dockhand_approver), which can only
# add a decision on its own 3PL's request. Running the approved call is the worker's job.

_CONSOLE_SQL = """
SELECT r.approval_number, r.brand_id, r.agent, r.subject, r.run_id, r.tool, r.value_cents,
       r.reason, r.requested_at, d.decision, d.decided_by, d.decided_at, d.note,
       o.result AS outcome,
       -- The run carried on from this decision and has since ended or paused again
       EXISTS (SELECT FROM dockhand.run_events resumed
               JOIN dockhand.run_events later
                 ON later.run_id = resumed.run_id AND later.seq > resumed.seq
                AND later.kind IN ('run_ended', 'run_paused')
               WHERE resumed.run_id = r.run_id AND resumed.kind = 'run_resumed'
                 AND resumed.data ->> 'approval_number' = r.approval_number) AS resumed,
       r.tool_input, r.rule
FROM dockhand.approval_requests r
LEFT JOIN dockhand.approval_decisions d USING (approval_number)
LEFT JOIN dockhand.approval_outcomes o USING (approval_number)
WHERE r.threepl_id = %(threepl)s
  AND r.requested_at >= (SELECT reset_at FROM simulator_clock WHERE id = 1)
  AND (%(number)s::TEXT IS NULL OR r.approval_number = %(number)s)
  AND (%(subject)s::TEXT IS NULL OR r.subject = %(subject)s)
  AND (%(status)s = 'all'
       OR (%(status)s = 'pending') = (d.approval_number IS NULL))
ORDER BY (d.approval_number IS NULL) DESC, r.requested_at DESC, r.approval_number DESC
LIMIT 200
"""


def console_requests(
    conn: psycopg.Connection,
    threepl: str,
    status: str = "all",
    number: str | None = None,
    subject: str | None = None,
) -> list[dict[str, Any]]:
    """A 3PL's approval requests since the warehouse's last reset, waiting ones first: each
    with its decision, its outcome, and whether its run has carried on since. status is
    "pending", "decided" or "all"; number or subject narrow it to one request or exception."""
    params = {"threepl": threepl, "status": status, "number": number, "subject": subject}
    return conn.cursor(row_factory=dict_row).execute(_CONSOLE_SQL, params).fetchall()


def tool_and_decision(
    conn: psycopg.Connection, threepl: str, approval_number: str
) -> tuple[str, str | None] | None:
    """The held tool and any decision on it, or None if the 3PL has no such request."""
    return conn.execute(
        """
        SELECT r.tool, d.decision
        FROM dockhand.approval_requests r
        LEFT JOIN dockhand.approval_decisions d USING (approval_number)
        WHERE r.approval_number = %s AND r.threepl_id = %s
        """,
        (approval_number, threepl),
    ).fetchone()


def add_decision(
    conn: psycopg.Connection, approval_number: str, decision: str, decided_by: str, note: str
) -> None:
    """Record a person's decision. A second decision on the same request raises
    psycopg.errors.UniqueViolation: one decision per request, by primary key."""
    conn.execute(
        "INSERT INTO dockhand.approval_decisions "
        "(approval_number, decision, decided_by, note) VALUES (%s, %s, %s, %s)",
        (approval_number, decision, decided_by, note),
    )
