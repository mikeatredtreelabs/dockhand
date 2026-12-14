"""The operations console's audit trail, dashboards and briefings (Phase 5 step 2b,
decision 0021).

All of it is for the 3PL's own staff (view_console) and reads as the data desk
(dockhand_web), behind row-level security, filtering by 3PL in its own WHERE too. The SQL
lives in the store modules (runs/store.py, briefing/store.py, warehouse/store.py); this
file turns their rows into the API's answers. Like the
queue, it counts only Dockhand records from after the warehouse's last reset
(simulator_clock.reset_at, decision 0018), except the budget: money spent this month is
spent, whatever the warehouse did.

Asking for a briefing only adds a request, as the decision desk (dockhand_approver); the
worker writes it with the model (worker/carry_on.py).
"""

from datetime import UTC, date, datetime
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from dockhand.accounts.roles import allowed
from dockhand.accounts.store import User
from dockhand.api.auth import requires
from dockhand.api.db import scoped_connection
from dockhand.api.settings import Settings, get_settings
from dockhand.briefing import store as briefing_store
from dockhand.runs import store as runs_store
from dockhand.warehouse import store as warehouse_store

router = APIRouter(prefix="/api/console")

Staff = Annotated[User, Depends(requires("view_console"))]
Requester = Annotated[User, Depends(requires("request_briefing"))]
SettingsDep = Annotated[Settings, Depends(get_settings)]


# --- Audit trail ---------------------------------------------------------------------


class RunSummary(BaseModel):
    run_id: str
    agent: str
    subject: str
    brand_id: str | None
    model: str
    parts: int
    status: str  # how its newest part ended
    stop_reason: str
    turns: int
    cost_usd: float
    started_at: datetime
    ended_at: datetime


class Event(BaseModel):
    seq: int
    kind: str
    at: datetime
    data: dict[str, Any]


class RunTrace(BaseModel):
    run_id: str
    agent: str | None
    subject: str | None
    brand_id: str | None
    model: str | None
    instructions_version: str | None
    policy_version: str | None
    parts: list[RunSummary]
    events: list[Event]


class Instructions(BaseModel):
    version: str
    agent: str
    instructions: str
    first_used: datetime


def _run_summaries(
    conn: psycopg.Connection, user: User, run_id: str | None = None, agent: str | None = None
) -> list[RunSummary]:
    return [
        RunSummary(**{**r, "cost_usd": float(r["cost_usd"])})
        for r in runs_store.run_summaries(conn, user.threepl_id, run_id, agent)
    ]


@router.get("/runs")
def runs(user: Staff, settings: SettingsDep, agent: str | None = None) -> list[RunSummary]:
    """The newest 100 runs since the warehouse's last reset, optionally for one agent."""
    with scoped_connection(settings.web_database_url, user) as conn:
        return _run_summaries(conn, user, agent=agent)


@router.get("/runs/{run_id}")
def run_trace(run_id: str, user: Staff, settings: SettingsDep) -> RunTrace:
    """Every step of one run, in order: its audit trail."""
    with scoped_connection(settings.web_database_url, user) as conn:
        rows = runs_store.run_events(conn, user.threepl_id, run_id)
        if not rows:
            raise HTTPException(status_code=404, detail="No such run.")
        parts = _run_summaries(conn, user, run_id=run_id)
    events = [Event(**r) for r in rows]
    started = next((e.data for e in events if e.kind == "run_started"), {})
    return RunTrace(
        run_id=run_id,
        agent=started.get("agent"),
        subject=started.get("subject") or (parts[0].subject if parts else None),
        brand_id=parts[0].brand_id if parts else None,
        model=started.get("model") or (parts[0].model if parts else None),
        instructions_version=started.get("instructions_version"),
        policy_version=started.get("policy_version"),
        parts=parts,
        events=events,
    )


@router.get("/instructions/{version}")
def instructions(version: str, user: Staff, settings: SettingsDep) -> Instructions:
    """The exact instructions text one version stands for (the same for every 3PL)."""
    with scoped_connection(settings.web_database_url, user) as conn:
        row = runs_store.instructions(conn, version)
    if row is None:
        raise HTTPException(status_code=404, detail="No such instructions version.")
    return Instructions(**row)


# --- Dashboards ----------------------------------------------------------------------


class AgentLine(BaseModel):
    agent: str
    runs: int
    stopped: int
    tokens: int
    cost_usd: float
    actions_held: int
    approved: int
    rejected: int
    override_rate_pct: float | None  # rejected of decided; None with nothing decided


class ModelLine(BaseModel):
    """What one model's calls cost (model routing, decision 0027)."""

    model: str  # the model id, or an older run's recorded name such as "sonnet"
    calls: int
    tokens: int
    cost_usd: float


class DayCost(BaseModel):
    day: date
    cost_usd: float


class DayVolume(BaseModel):
    day: date  # simulated day
    type: str
    count: int


class StoppedRun(BaseModel):
    run_id: str
    agent: str
    subject: str
    stop_reason: str
    ended_at: datetime


class Dashboard(BaseModel):
    month: str
    months: list[str]
    since: datetime  # the start of the month, or the last reset if later
    budget_usd: float | None
    spent_this_month_usd: float  # every run this month, before or after a reset
    agents: list[AgentLine]
    models: list[ModelLine]
    daily_cost: list[DayCost]
    exception_volume: list[DayVolume]
    stopped_runs: list[StoppedRun]


def _month_bounds(month: str) -> tuple[datetime, datetime]:
    start = datetime.strptime(month, "%Y-%m").replace(tzinfo=UTC)
    end = (
        start.replace(year=start.year + 1, month=1)
        if start.month == 12
        else start.replace(month=start.month + 1)
    )
    return start, end


@router.get("/dashboard")
def dashboard(
    user: Staff,
    settings: SettingsDep,
    month: Annotated[str | None, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")] = None,
) -> Dashboard:
    month = month or datetime.now(UTC).strftime("%Y-%m")
    start, end = _month_bounds(month)
    threepl = user.threepl_id
    with scoped_connection(settings.web_database_url, user) as conn:
        since = max(start, warehouse_store.reset_at(conn))
        months = runs_store.months_with_runs(conn, threepl)
        budget = runs_store.monthly_budget(conn, threepl)
        spent = runs_store.spent(conn, threepl, start, end)
        runs = runs_store.runs_by_agent(conn, threepl, since, end)
        held = runs_store.held_by_agent(conn, threepl, since, end)
        by_model = runs_store.cost_by_model(conn, threepl, since, end)
        daily = runs_store.daily_cost(conn, threepl, since, end)
        volume = warehouse_store.exception_volume(conn, threepl)
        stopped = runs_store.stopped_runs(conn, threepl, since, end)
    decided = {h["agent"]: (h["held"], h["approved"], h["rejected"]) for h in held}
    agents = []
    for r in runs:
        n, ok, no = decided.get(r["agent"], (0, 0, 0))
        agents.append(
            AgentLine(
                agent=r["agent"],
                runs=r["runs"],
                stopped=r["stopped"],
                tokens=int(r["tokens"]),
                cost_usd=float(r["cost_usd"]),
                actions_held=n,
                approved=ok,
                rejected=no,
                override_rate_pct=round(100 * no / (ok + no), 1) if ok + no else None,
            )
        )
    agents.sort(key=lambda line: line.cost_usd, reverse=True)
    if month not in months:
        months = sorted({*months, month}, reverse=True)
    return Dashboard(
        month=month,
        months=months,
        since=since,
        budget_usd=float(budget) if budget is not None else None,
        spent_this_month_usd=float(spent),
        agents=agents,
        models=[
            ModelLine(
                model=m["model"],
                calls=m["calls"],
                tokens=int(m["tokens"]),
                cost_usd=float(m["cost_usd"]),
            )
            for m in by_model
        ],  # fmt: skip
        daily_cost=[DayCost(day=d["day"], cost_usd=float(d["cost_usd"])) for d in daily],
        exception_volume=[DayVolume(**v) for v in volume],
        stopped_runs=[StoppedRun(**{**r, "run_id": r["run_id"] or ""}) for r in stopped],
    )


# --- Briefings -----------------------------------------------------------------------


class BriefingSummary(BaseModel):
    briefing_number: str
    run_id: str
    headline: str
    written_at: datetime


class BriefingRequest(BaseModel):
    request_number: str
    requested_by: str
    requested_at: datetime
    result: str | None  # the worker's outcome; None while it is being written
    briefing_number: str | None


class Briefings(BaseModel):
    briefings: list[BriefingSummary]
    latest_request: BriefingRequest | None
    can_request: bool


class Briefing(BaseModel):
    briefing_number: str
    run_id: str
    body: str
    figures: dict[str, Any]
    findings: dict[str, Any] | None
    written_at: datetime


def _headline(body: str) -> str:
    first = next((line for line in body.splitlines() if line.strip()), "")
    return first.replace("**", "").strip()[:200]


def _latest_request(conn: psycopg.Connection, user: User) -> BriefingRequest | None:
    row = briefing_store.latest_request(conn, user.threepl_id)
    return BriefingRequest(**row) if row else None


@router.get("/briefings")
def briefings(user: Staff, settings: SettingsDep) -> Briefings:
    with scoped_connection(settings.web_database_url, user) as conn:
        rows = briefing_store.recent_briefings(conn, user.threepl_id)
        latest = _latest_request(conn, user)
    return Briefings(
        briefings=[
            BriefingSummary(
                briefing_number=r["briefing_number"],
                run_id=r["run_id"],
                headline=_headline(r["body"]),
                written_at=r["written_at"],
            )
            for r in rows
        ],
        latest_request=latest,
        can_request=allowed(user.role, "request_briefing"),
    )


@router.get("/briefings/{briefing_number}")
def briefing(briefing_number: str, user: Staff, settings: SettingsDep) -> Briefing:
    with scoped_connection(settings.web_database_url, user) as conn:
        row = briefing_store.get_briefing(conn, user.threepl_id, briefing_number)
    if row is None:
        raise HTTPException(status_code=404, detail="No such briefing.")
    return Briefing(**row)


@router.post("/briefings/request", status_code=202)
def request_briefing(user: Requester, settings: SettingsDep) -> BriefingRequest:
    """Ask the worker for a new briefing. Refused while one is still being written, or when
    the 3PL has no AI budget left this month."""
    with scoped_connection(settings.web_database_url, user) as conn:
        budget_left = runs_store.budget_left(conn, user.threepl_id)
    if budget_left is None:
        raise HTTPException(status_code=409, detail="Your 3PL has no AI budget set.")
    if budget_left <= 0:
        raise HTTPException(status_code=409, detail="This month's AI budget is used up.")
    with scoped_connection(settings.approver_database_url, user, read_only=False) as conn:
        row = briefing_store.add_request(conn, user.threepl_id, f"{user.name} ({user.user_number})")
    if row is None:
        raise HTTPException(status_code=409, detail="A briefing is already being written.")
    return BriefingRequest(**row, result=None, briefing_number=None)
