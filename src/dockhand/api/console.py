"""The operations console's data: the exceptions queue and the approval queue
(Phase 5 step 2a, decision 0020).

Everything here is for the 3PL's own staff (the view_console permission). Reads use the
data desk (dockhand_web), behind row-level security, and filter by 3PL in their own WHERE
too. A decision is written by the decision desk (dockhand_approver), which can only add a
decision on a request of the user's own 3PL. Running the approved call and carrying on the
paused run is the worker's job (worker/carry_on.py): the web app never changes the
warehouse or calls the model.
"""

from datetime import datetime
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from dockhand.accounts.roles import may_decide
from dockhand.accounts.store import User
from dockhand.api.auth import requires
from dockhand.api.db import scoped_connection
from dockhand.api.settings import Settings, get_settings
from dockhand.approvals.store import ApprovalError, still_allowed
from dockhand.harness.permissions import load_policy

router = APIRouter(prefix="/api/console")

Staff = Annotated[User, Depends(requires("view_console"))]
SettingsDep = Annotated[Settings, Depends(get_settings)]

# Every query below counts only Dockhand records from after the warehouse's last reset
# (simulator_clock.reset_at): exception numbers start again at each reset (decision 0018).

# The most characters of an agent's answer shown in a list; the detail page shows it all
SUMMARY_LENGTH = 300


class ExceptionRow(BaseModel):
    exception_number: str
    brand_id: str
    type: str
    status: str
    created_at: datetime
    value_cents: int  # the short or damaged value the warehouse recorded; 0 if none
    state: Literal["not_yet_worked", "worked_by_agent", "waiting_for_person"]
    agent: str | None  # the agent of the newest run on it
    run_status: str | None  # completed, paused or stopped
    stop_reason: str | None
    run_id: str | None
    pending_approval: str | None
    summary: str | None  # the start of the newest run's final answer


class RunPart(BaseModel):
    run_id: str
    part: int
    agent: str
    status: str
    stop_reason: str
    turns: int
    cost_usd: float
    ended_at: datetime


class ApprovalRow(BaseModel):
    approval_number: str
    brand_id: str | None
    agent: str
    subject: str
    run_id: str | None
    tool: str
    value_cents: int | None
    reason: str
    requested_at: datetime
    decision: str | None
    decided_by: str | None
    decided_at: datetime | None
    note: str | None
    outcome: str | None
    progress: Literal["pending", "carrying_out", "done"]
    can_decide: bool  # whether the signed-in user's role may decide it


class ExceptionDetail(BaseModel):
    exception: ExceptionRow
    details: list[dict[str, Any]]
    runs: list[RunPart]
    approvals: list[ApprovalRow]
    answer: str | None
    findings: dict[str, Any] | None


class Evidence(BaseModel):
    tool: str
    input: dict[str, Any]
    output: str


class ApprovalDetail(BaseModel):
    approval: ApprovalRow
    tool_input: dict[str, Any]
    rule: str
    evidence: list[Evidence]  # what the agent looked up before asking
    answer_after: str | None  # the agent's final answer once the run carried on


class DecisionIn(BaseModel):
    decision: Literal["approved", "rejected"]
    note: str = Field(default="", max_length=500)


_EXCEPTIONS_SQL = """
WITH latest AS (
    SELECT DISTINCT ON (subject) subject, run_id, agent, status, stop_reason
    FROM dockhand.agent_runs
    WHERE threepl_id = %(threepl)s
      AND ended_at >= (SELECT reset_at FROM simulator_clock WHERE id = 1)
    ORDER BY subject, ended_at DESC, part DESC
),
pending AS (
    SELECT r.subject, min(r.approval_number) AS approval_number
    FROM dockhand.approval_requests r
    WHERE r.threepl_id = %(threepl)s
      AND r.requested_at >= (SELECT reset_at FROM simulator_clock WHERE id = 1)
      AND NOT EXISTS (SELECT FROM dockhand.approval_decisions d
                      WHERE d.approval_number = r.approval_number)
    GROUP BY r.subject
)
SELECT e.exception_number, e.brand_id, e.type, e.status, e.created_at,
       (SELECT COALESCE(sum(COALESCE((line ->> 'short_value_cents')::BIGINT,
                                     (line ->> 'damaged_value_cents')::BIGINT, 0)), 0)
          FROM jsonb_array_elements(e.details) AS line),
       l.agent, l.status, l.stop_reason, l.run_id, p.approval_number,
       (SELECT ev.data ->> 'answer' FROM dockhand.run_events ev
         WHERE ev.run_id = l.run_id AND ev.kind = 'run_ended'
         ORDER BY ev.seq DESC LIMIT 1),
       e.details
FROM exceptions e
LEFT JOIN latest l ON l.subject = e.exception_number
LEFT JOIN pending p ON p.subject = e.exception_number
WHERE e.threepl_id = %(threepl)s AND e.status = %(status)s
  AND (%(number)s::TEXT IS NULL OR e.exception_number = %(number)s)
ORDER BY e.created_at DESC, e.exception_number DESC
LIMIT 200
"""


def _state(run_status: str | None, pending: str | None) -> str:
    if pending or run_status in ("paused", "stopped"):
        return "waiting_for_person"
    if run_status == "completed":
        return "worked_by_agent"
    return "not_yet_worked"


def _exception_rows(
    conn: psycopg.Connection, user: User, status: str, number: str | None = None
) -> list[tuple[ExceptionRow, str | None, list]]:
    rows = conn.execute(
        _EXCEPTIONS_SQL, {"threepl": user.threepl_id, "status": status, "number": number}
    ).fetchall()
    result = []
    for r in rows:
        answer = r[11]
        row = ExceptionRow(
            exception_number=r[0],
            brand_id=r[1],
            type=r[2],
            status=r[3],
            created_at=r[4],
            value_cents=int(r[5]),
            state=_state(r[7], r[10]),
            agent=r[6],
            run_status=r[7],
            stop_reason=r[8],
            run_id=r[9],
            pending_approval=r[10],
            summary=answer[:SUMMARY_LENGTH] if answer else None,
        )
        result.append((row, answer, r[12]))
    return result


@router.get("/exceptions")
def exceptions(
    user: Staff, settings: SettingsDep, status: Literal["open", "resolved"] = "open"
) -> list[ExceptionRow]:
    with scoped_connection(settings.web_database_url, user) as conn:
        return [row for row, _, _ in _exception_rows(conn, user, status)]


_APPROVALS_SQL = """
SELECT r.approval_number, r.brand_id, r.agent, r.subject, r.run_id, r.tool, r.value_cents,
       r.reason, r.requested_at, d.decision, d.decided_by, d.decided_at, d.note, o.result,
       -- The run carried on from this decision and has since ended or paused again
       EXISTS (SELECT FROM dockhand.run_events resumed
               JOIN dockhand.run_events later
                 ON later.run_id = resumed.run_id AND later.seq > resumed.seq
                AND later.kind IN ('run_ended', 'run_paused')
               WHERE resumed.run_id = r.run_id AND resumed.kind = 'run_resumed'
                 AND resumed.data ->> 'approval_number' = r.approval_number),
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


def _progress(decision: str | None, outcome: str | None, run_id: str | None, resumed: bool):
    if decision is None:
        return "pending"
    ran = decision == "rejected" or outcome is not None
    if ran and (run_id is None or resumed):
        return "done"
    return "carrying_out"


def _approval_rows(
    conn: psycopg.Connection,
    user: User,
    status: str = "all",
    number: str | None = None,
    subject: str | None = None,
) -> list[tuple[ApprovalRow, dict, str]]:
    rows = conn.execute(
        _APPROVALS_SQL,
        {"threepl": user.threepl_id, "status": status, "number": number, "subject": subject},
    ).fetchall()
    return [
        (
            ApprovalRow(
                approval_number=r[0],
                brand_id=r[1],
                agent=r[2],
                subject=r[3],
                run_id=r[4],
                tool=r[5],
                value_cents=r[6],
                reason=r[7],
                requested_at=r[8],
                decision=r[9],
                decided_by=r[10],
                decided_at=r[11],
                note=r[12],
                outcome=r[13],
                progress=_progress(r[9], r[13], r[4], r[14]),
                can_decide=r[9] is None and may_decide(user.role, r[5]),
            ),
            r[15],
            r[16],
        )
        for r in rows
    ]


@router.get("/exceptions/{exception_number}")
def exception_detail(exception_number: str, user: Staff, settings: SettingsDep) -> ExceptionDetail:
    with scoped_connection(settings.web_database_url, user) as conn:
        found = _exception_rows(conn, user, "open", exception_number) or _exception_rows(
            conn, user, "resolved", exception_number
        )
        if not found:
            raise HTTPException(status_code=404, detail="No such exception.")
        row, answer, details = found[0]
        runs = conn.execute(
            """
            SELECT run_id, part, agent, status, stop_reason, turns, cost_usd, ended_at
            FROM dockhand.agent_runs
            WHERE threepl_id = %s AND subject = %s
              AND ended_at >= (SELECT reset_at FROM simulator_clock WHERE id = 1)
            ORDER BY ended_at, part
            """,
            (user.threepl_id, exception_number),
        ).fetchall()
        findings = None
        if row.run_id:
            ended = conn.execute(
                "SELECT data -> 'findings' FROM dockhand.run_events "
                "WHERE run_id = %s AND kind = 'run_ended' ORDER BY seq DESC LIMIT 1",
                (row.run_id,),
            ).fetchone()
            findings = ended[0] if ended else None
        approvals = [a for a, _, _ in _approval_rows(conn, user, subject=exception_number)]
    return ExceptionDetail(
        exception=row,
        details=details,
        runs=[
            RunPart(
                run_id=r[0],
                part=r[1],
                agent=r[2],
                status=r[3],
                stop_reason=r[4],
                turns=r[5],
                cost_usd=float(r[6]),
                ended_at=r[7],
            )
            for r in runs
        ],
        approvals=approvals,
        answer=answer,
        findings=findings,
    )


@router.get("/approvals")
def approvals(
    user: Staff,
    settings: SettingsDep,
    status: Literal["pending", "decided", "all"] = "all",
) -> list[ApprovalRow]:
    with scoped_connection(settings.web_database_url, user) as conn:
        return [a for a, _, _ in _approval_rows(conn, user, status)]


@router.get("/approvals/{approval_number}")
def approval_detail(approval_number: str, user: Staff, settings: SettingsDep) -> ApprovalDetail:
    with scoped_connection(settings.web_database_url, user) as conn:
        found = _approval_rows(conn, user, number=approval_number)
        if not found:
            raise HTTPException(status_code=404, detail="No such approval request.")
        row, tool_input, rule = found[0]
        evidence: list[Evidence] = []
        answer_after = None
        if row.run_id:
            events = conn.execute(
                "SELECT kind, data FROM dockhand.run_events WHERE run_id = %s ORDER BY seq",
                (row.run_id,),
            ).fetchall()
            evidence, answer_after = _read_events(events, approval_number)
    return ApprovalDetail(
        approval=row,
        tool_input=tool_input,
        rule=rule,
        evidence=evidence,
        answer_after=answer_after,
    )


def _read_events(events: list[tuple[str, dict]], approval_number: str):
    """What the agent looked up before asking for this approval, and its final answer after
    the run carried on from this decision."""
    evidence: list[Evidence] = []
    inputs: list[dict] = []
    asked = resumed = False
    answer_after = None
    for kind, data in events:
        if kind == "approval_requested" and data.get("approval_number") == approval_number:
            asked = True
        elif kind == "run_resumed" and data.get("approval_number") == approval_number:
            resumed = True
        elif not asked and kind == "tool_requested":
            inputs.append(data.get("input") or {})
        elif not asked and kind == "tool_result" and data.get("ran"):
            tool_input = inputs[-1] if inputs else {}
            evidence.append(Evidence(tool=data["tool"], input=tool_input, output=data["output"]))
        elif resumed and kind == "run_ended":
            answer_after = data.get("answer")
    return evidence, answer_after


@router.post("/approvals/{approval_number}/decision", status_code=202)
def decide(
    approval_number: str, body: DecisionIn, user: Staff, settings: SettingsDep
) -> ApprovalRow:
    """Record a person's decision. The worker then runs an approved call and carries on the
    paused run; the response says the decision is being carried out."""
    with scoped_connection(settings.approver_database_url, user, read_only=False) as conn:
        found = conn.execute(
            """
            SELECT r.tool, d.decision
            FROM dockhand.approval_requests r
            LEFT JOIN dockhand.approval_decisions d USING (approval_number)
            WHERE r.approval_number = %s AND r.threepl_id = %s
            """,
            (approval_number, user.threepl_id),
        ).fetchone()
        if found is None:
            raise HTTPException(status_code=404, detail="No such approval request.")
        tool, decided = found
        if decided is not None:
            raise HTTPException(status_code=409, detail=f"Already {decided}.")
        if not may_decide(user.role, tool):
            raise HTTPException(status_code=403, detail="Your role cannot decide this request.")
        if body.decision == "approved":
            try:
                still_allowed(load_policy(), tool)
            except ApprovalError as error:
                raise HTTPException(status_code=409, detail=str(error)) from None
        try:
            conn.execute(
                "INSERT INTO dockhand.approval_decisions "
                "(approval_number, decision, decided_by, note) VALUES (%s, %s, %s, %s)",
                (approval_number, body.decision, f"{user.name} ({user.user_number})", body.note),
            )
        except psycopg.errors.UniqueViolation:
            raise HTTPException(status_code=409, detail="Already decided.") from None
    with scoped_connection(settings.web_database_url, user) as conn:
        return _approval_rows(conn, user, number=approval_number)[0][0]
