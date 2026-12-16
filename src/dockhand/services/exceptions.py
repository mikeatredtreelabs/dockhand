"""Exceptions and approval requests, as the operations console shows them (decision 0020),
and as the MCP server returns them (decision 0030). For the 3PL's own staff.

Every query counts only Dockhand records from after the warehouse's last reset
(simulator_clock.reset_at): exception numbers start again at each reset (decision 0018).
"""

from datetime import datetime
from typing import Any, Literal

import psycopg
from pydantic import BaseModel

from dockhand.accounts.roles import may_decide
from dockhand.accounts.store import User
from dockhand.approvals import store as approvals_store
from dockhand.runs import store as runs_store
from dockhand.warehouse import store as warehouse_store

# The most characters of an agent's answer shown in a list; the detail shows it all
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


def _state(run_status: str | None, pending: str | None) -> str:
    if pending or run_status in ("paused", "stopped"):
        return "waiting_for_person"
    if run_status == "completed":
        return "worked_by_agent"
    return "not_yet_worked"


def exception_rows(
    conn: psycopg.Connection, user: User, status: str, number: str | None = None
) -> list[tuple[ExceptionRow, str | None, list]]:
    """The 3PL's exceptions of one status (or the one numbered), each with the newest run's
    full answer and the warehouse's details."""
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


def _progress(decision: str | None, outcome: str | None, run_id: str | None, resumed: bool):
    if decision is None:
        return "pending"
    ran = decision == "rejected" or outcome is not None
    if ran and (run_id is None or resumed):
        return "done"
    return "carrying_out"


def approval_rows(
    conn: psycopg.Connection,
    user: User,
    status: str = "all",
    number: str | None = None,
    subject: str | None = None,
) -> list[tuple[ApprovalRow, dict, str]]:
    """The 3PL's approval requests (pending, decided or all; or the one numbered, or those
    about one exception), each with the held call's input and the rule that held it."""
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


def exception_detail(
    conn: psycopg.Connection, user: User, exception_number: str
) -> ExceptionDetail | None:
    """One exception with its runs, approval requests and the agent's answer, or None if
    this person's 3PL has no such exception."""
    found = exception_rows(conn, user, "open", exception_number) or exception_rows(
        conn, user, "resolved", exception_number
    )
    if not found:
        return None
    row, answer, details = found[0]
    runs = runs_store.run_parts(conn, user.threepl_id, exception_number)
    findings = runs_store.final_findings(conn, row.run_id) if row.run_id else None
    approvals = [a for a, _, _ in approval_rows(conn, user, subject=exception_number)]
    return ExceptionDetail(
        exception=row,
        details=details,
        runs=[RunPart(**{**r, "cost_usd": float(r["cost_usd"])}) for r in runs],
        approvals=approvals,
        answer=answer,
        findings=findings,
    )
