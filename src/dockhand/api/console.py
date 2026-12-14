"""The operations console's data: the exceptions queue and the approval queue
(Phase 5 step 2a, decision 0020).

Everything here is for the 3PL's own staff (the view_console permission). Reads use the
data desk (dockhand_web), behind row-level security, and filter by 3PL in their own WHERE
too; the SQL lives in the store modules (warehouse/store.py, approvals/store.py,
runs/store.py), and this file turns their rows into the API's answers. A decision is
written by the decision desk (dockhand_approver), which can only add a decision on a
request of the user's own 3PL. Running the approved call and carrying on the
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
from dockhand.approvals import store as approvals_store
from dockhand.approvals.store import ApprovalError, still_allowed
from dockhand.harness.permissions import load_policy
from dockhand.runs import store as runs_store
from dockhand.warehouse import store as warehouse_store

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


def _state(run_status: str | None, pending: str | None) -> str:
    if pending or run_status in ("paused", "stopped"):
        return "waiting_for_person"
    if run_status == "completed":
        return "worked_by_agent"
    return "not_yet_worked"


def _exception_rows(
    conn: psycopg.Connection, user: User, status: str, number: str | None = None
) -> list[tuple[ExceptionRow, str | None, list]]:
    result = []
    for r in warehouse_store.exception_queue(conn, user.threepl_id, status, number):
        answer = r["answer"]
        row = ExceptionRow(
            exception_number=r["exception_number"],
            brand_id=r["brand_id"],
            type=r["type"],
            status=r["status"],
            created_at=r["created_at"],
            value_cents=int(r["value_cents"]),
            state=_state(r["run_status"], r["pending_approval"]),
            agent=r["agent"],
            run_status=r["run_status"],
            stop_reason=r["stop_reason"],
            run_id=r["run_id"],
            pending_approval=r["pending_approval"],
            summary=answer[:SUMMARY_LENGTH] if answer else None,
        )
        result.append((row, answer, r["details"]))
    return result


@router.get("/exceptions")
def exceptions(
    user: Staff, settings: SettingsDep, status: Literal["open", "resolved"] = "open"
) -> list[ExceptionRow]:
    with scoped_connection(settings.web_database_url, user) as conn:
        return [row for row, _, _ in _exception_rows(conn, user, status)]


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
    rows = approvals_store.console_requests(conn, user.threepl_id, status, number, subject)
    return [
        (
            ApprovalRow(
                approval_number=r["approval_number"],
                brand_id=r["brand_id"],
                agent=r["agent"],
                subject=r["subject"],
                run_id=r["run_id"],
                tool=r["tool"],
                value_cents=r["value_cents"],
                reason=r["reason"],
                requested_at=r["requested_at"],
                decision=r["decision"],
                decided_by=r["decided_by"],
                decided_at=r["decided_at"],
                note=r["note"],
                outcome=r["outcome"],
                progress=_progress(r["decision"], r["outcome"], r["run_id"], r["resumed"]),
                can_decide=r["decision"] is None and may_decide(user.role, r["tool"]),
            ),
            r["tool_input"],
            r["rule"],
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
        runs = runs_store.run_parts(conn, user.threepl_id, exception_number)
        findings = runs_store.final_findings(conn, row.run_id) if row.run_id else None
        approvals = [a for a, _, _ in _approval_rows(conn, user, subject=exception_number)]
    return ExceptionDetail(
        exception=row,
        details=details,
        runs=[RunPart(**{**r, "cost_usd": float(r["cost_usd"])}) for r in runs],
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
            events = runs_store.events_in_order(conn, row.run_id)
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
        found = approvals_store.tool_and_decision(conn, user.threepl_id, approval_number)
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
            approvals_store.add_decision(
                conn,
                approval_number,
                body.decision,
                f"{user.name} ({user.user_number})",
                body.note,
            )
        except psycopg.errors.UniqueViolation:
            raise HTTPException(status_code=409, detail="Already decided.") from None
    with scoped_connection(settings.web_database_url, user) as conn:
        return _approval_rows(conn, user, number=approval_number)[0][0]
