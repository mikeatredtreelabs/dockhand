"""The operations console's data: the exceptions queue and the approval queue
(Phase 5 step 2a, decision 0020).

Everything here is for the 3PL's own staff (the view_console permission). Reads use the
data desk (dockhand_web), behind row-level security, and filter by 3PL in their own WHERE
too; the SQL lives in the store modules (warehouse/store.py, approvals/store.py,
runs/store.py), and the shared service layer (services/exceptions.py) turns their rows into
answers, the same ones the MCP server gives (decision 0030). A decision is
written by the decision desk (dockhand_approver), which can only add a decision on a
request of the user's own 3PL. Running the approved call and carrying on the
paused run is the worker's job (worker/carry_on.py): the web app never changes the
warehouse or calls the model.
"""

from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from dockhand import privacy
from dockhand.accounts.roles import may_decide
from dockhand.accounts.store import User
from dockhand.api.auth import requires
from dockhand.api.db import scoped_connection
from dockhand.api.settings import Settings, get_settings
from dockhand.approvals import store as approvals_store
from dockhand.approvals.store import ApprovalError, still_allowed
from dockhand.harness.permissions import load_policy
from dockhand.reply_numbers import Lookup, unsupported_numbers
from dockhand.runs import store as runs_store
from dockhand.services import exceptions as exceptions_service
from dockhand.services.exceptions import (
    ApprovalRow,
    ExceptionDetail,
    ExceptionRow,
    approval_rows,
    exception_rows,
)

router = APIRouter(prefix="/api/console")

Staff = Annotated[User, Depends(requires("view_console"))]
SettingsDep = Annotated[Settings, Depends(get_settings)]


class Evidence(BaseModel):
    tool: str
    input: dict[str, Any]
    output: str
    truncated: bool = False  # the event stream kept only the first 4,000 characters


class ReplyReview(BaseModel):
    """The reply checker's verdict on a drafted reply (decision 0039). It only advises."""

    verdict: Literal["ok", "check", "no_verdict"]  # no_verdict: the checker couldn't finish
    problems: list[str]
    run_id: str


class ApprovalDetail(BaseModel):
    approval: ApprovalRow
    tool_input: dict[str, Any]
    rule: str
    evidence: list[Evidence]  # what the agent looked up before asking
    answer_after: str | None  # the agent's final answer once the run carried on
    # Personal data in the held call's text, in plain words (privacy.py, decision 0038)
    warnings: list[str] = []
    # For a drafted reply (decision 0039): numbers not in anything the agent looked up
    # (code), and the reply checker's verdict (a second model), or None if it didn't run
    number_problems: list[str] = []
    review: ReplyReview | None = None


class DecisionIn(BaseModel):
    decision: Literal["approved", "rejected"]
    note: str = Field(default="", max_length=500)


@router.get("/exceptions")
def exceptions(
    user: Staff, settings: SettingsDep, status: Literal["open", "resolved"] = "open"
) -> list[ExceptionRow]:
    with scoped_connection(settings.web_database_url, user) as conn:
        return [row for row, _, _ in exception_rows(conn, user, status)]


@router.get("/exceptions/{exception_number}")
def exception_detail(exception_number: str, user: Staff, settings: SettingsDep) -> ExceptionDetail:
    with scoped_connection(settings.web_database_url, user) as conn:
        detail = exceptions_service.exception_detail(conn, user, exception_number)
    if detail is None:
        raise HTTPException(status_code=404, detail="No such exception.")
    return detail


@router.get("/approvals")
def approvals(
    user: Staff,
    settings: SettingsDep,
    status: Literal["pending", "decided", "all"] = "all",
) -> list[ApprovalRow]:
    with scoped_connection(settings.web_database_url, user) as conn:
        return [a for a, _, _ in approval_rows(conn, user, status)]


@router.get("/approvals/{approval_number}")
def approval_detail(approval_number: str, user: Staff, settings: SettingsDep) -> ApprovalDetail:
    with scoped_connection(settings.web_database_url, user) as conn:
        found = approval_rows(conn, user, number=approval_number)
        if not found:
            raise HTTPException(status_code=404, detail="No such approval request.")
        row, tool_input, rule = found[0]
        evidence: list[Evidence] = []
        answer_after = None
        if row.run_id:
            events = runs_store.events_in_order(conn, row.run_id)
            evidence, answer_after = _read_events(events, approval_number)
        number_problems: list[str] = []
        review = None
        if row.tool == "send_reply":
            lookups = [Lookup(e.tool, e.input, e.output) for e in evidence]
            number_problems = unsupported_numbers(str(tool_input.get("text", "")), lookups)
            if number_problems and any(e.truncated for e in evidence):
                # Only the start of a long lookup is kept, so a number may be flagged
                # although the agent saw it: say so rather than warn falsely
                number_problems.append(TRUNCATED_NOTE)
            review = _review(conn, user.threepl_id, approval_number)
    return ApprovalDetail(
        approval=row,
        tool_input=tool_input,
        rule=rule,
        evidence=evidence,
        answer_after=answer_after,
        warnings=_warnings(tool_input),
        number_problems=number_problems,
        review=review,
    )


MAX_PROBLEMS = 10
TRUNCATED_NOTE = (
    "Some lookups were too long to keep in full, so a number above may be one the agent "
    "did see. Check it against the records."
)


def _review(conn: psycopg.Connection, threepl: str, approval_number: str) -> ReplyReview | None:
    """The reply checker's latest verdict on this request: its run's subject is the
    approval number. A run without a usable verdict says so rather than hiding it."""
    parts = runs_store.run_parts(conn, threepl, approval_number)
    runs = [r for r in parts if r["agent"] == "reply_check"]
    if not runs:
        return None
    run_id = runs[-1]["run_id"]
    findings = runs_store.final_findings(conn, run_id)
    verdict = findings.get("verdict") if isinstance(findings, dict) else None
    problems = findings.get("problems") if isinstance(findings, dict) else None
    if verdict not in ("ok", "check"):
        return ReplyReview(verdict="no_verdict", problems=[], run_id=run_id)
    shown = [str(p)[:300] for p in problems[:MAX_PROBLEMS]] if isinstance(problems, list) else []
    return ReplyReview(verdict=verdict, problems=shown, run_id=run_id)


def _warnings(tool_input: dict[str, Any]) -> list[str]:
    """What the approver should check in the text the agent wants to send or record."""
    notes: list[str] = []
    for value in tool_input.values():
        if isinstance(value, str):
            notes += [n for n in privacy.warnings(value) if n not in notes]
    return notes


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
            evidence.append(
                Evidence(
                    tool=data["tool"],
                    input=tool_input,
                    output=data["output"],
                    truncated=bool(data.get("truncated")),
                )
            )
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
        return approval_rows(conn, user, number=approval_number)[0][0]
