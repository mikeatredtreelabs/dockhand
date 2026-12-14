"""The operations console's audit trail, dashboards and briefings (Phase 5 step 2b,
decision 0021).

All of it is for the 3PL's own staff (view_console) and reads as the data desk
(dockhand_web), behind row-level security, filtering by 3PL in its own WHERE too. Like the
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


_RUNS_SQL = """
SELECT run_id, min(agent), min(subject), min(brand_id), min(model), count(*),
       (array_agg(status ORDER BY part DESC))[1],
       (array_agg(stop_reason ORDER BY part DESC))[1],
       sum(turns), sum(cost_usd), min(started_at), max(ended_at)
FROM dockhand.agent_runs
WHERE threepl_id = %(threepl)s AND run_id IS NOT NULL
  AND ended_at >= (SELECT reset_at FROM simulator_clock WHERE id = 1)
  AND (%(run_id)s::TEXT IS NULL OR run_id = %(run_id)s)
  AND (%(agent)s::TEXT IS NULL OR agent = %(agent)s)
GROUP BY run_id
ORDER BY max(ended_at) DESC
LIMIT 100
"""


def _run_summaries(
    conn: psycopg.Connection, user: User, run_id: str | None = None, agent: str | None = None
) -> list[RunSummary]:
    rows = conn.execute(
        _RUNS_SQL, {"threepl": user.threepl_id, "run_id": run_id, "agent": agent}
    ).fetchall()
    return [
        RunSummary(
            run_id=r[0],
            agent=r[1],
            subject=r[2],
            brand_id=r[3],
            model=r[4],
            parts=r[5],
            status=r[6],
            stop_reason=r[7],
            turns=r[8],
            cost_usd=float(r[9]),
            started_at=r[10],
            ended_at=r[11],
        )
        for r in rows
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
        rows = conn.execute(
            """
            SELECT seq, kind, at, data FROM dockhand.run_events
            WHERE run_id = %s AND threepl_id = %s
              AND at >= (SELECT reset_at FROM simulator_clock WHERE id = 1)
            ORDER BY seq
            """,
            (run_id, user.threepl_id),
        ).fetchall()
        if not rows:
            raise HTTPException(status_code=404, detail="No such run.")
        parts = _run_summaries(conn, user, run_id=run_id)
    events = [Event(seq=r[0], kind=r[1], at=r[2], data=r[3]) for r in rows]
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
        row = conn.execute(
            "SELECT version, agent, instructions, first_used FROM dockhand.instruction_versions "
            "WHERE version = %s",
            (version,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="No such instructions version.")
    return Instructions(version=row[0], agent=row[1], instructions=row[2], first_used=row[3])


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
    p = {"threepl": user.threepl_id, "start": start, "end": end}
    with scoped_connection(settings.web_database_url, user) as conn:
        reset_at = conn.execute("SELECT reset_at FROM simulator_clock WHERE id = 1").fetchone()[0]
        since = max(start, reset_at)
        p["since"] = since
        months = [
            r[0]
            for r in conn.execute(
                """
                SELECT DISTINCT to_char(ended_at AT TIME ZONE 'UTC', 'YYYY-MM')
                FROM dockhand.agent_runs
                WHERE threepl_id = %(threepl)s
                  AND ended_at >= (SELECT reset_at FROM simulator_clock WHERE id = 1)
                ORDER BY 1 DESC
                """,
                p,
            )
        ]
        budget = conn.execute(
            "SELECT monthly_usd FROM dockhand.ai_budgets WHERE threepl_id = %(threepl)s", p
        ).fetchone()
        spent = conn.execute(
            """
            SELECT coalesce(sum(cost_usd), 0) FROM dockhand.agent_runs
            WHERE threepl_id = %(threepl)s AND started_at >= %(start)s AND started_at < %(end)s
            """,
            p,
        ).fetchone()[0]
        runs = conn.execute(
            """
            SELECT agent, count(DISTINCT coalesce(run_id, id::TEXT)),
                   count(*) FILTER (WHERE status = 'stopped'),
                   coalesce(sum(tokens), 0), coalesce(sum(cost_usd), 0)
            FROM dockhand.agent_runs
            WHERE threepl_id = %(threepl)s AND ended_at >= %(since)s AND ended_at < %(end)s
            GROUP BY agent
            """,
            p,
        ).fetchall()
        held = conn.execute(
            """
            SELECT r.agent, count(*),
                   count(*) FILTER (WHERE d.decision = 'approved'),
                   count(*) FILTER (WHERE d.decision = 'rejected')
            FROM dockhand.approval_requests r
            LEFT JOIN dockhand.approval_decisions d USING (approval_number)
            WHERE r.threepl_id = %(threepl)s
              AND r.requested_at >= %(since)s AND r.requested_at < %(end)s
            GROUP BY r.agent
            """,
            p,
        ).fetchall()
        # Model routing: each model call records its model. Calls from before routing did
        # not, so they take the model their run recorded in the ledger.
        by_model = conn.execute(
            """
            SELECT coalesce(e.data ->> 'model',
                            (SELECT min(a.model) FROM dockhand.agent_runs a
                             WHERE a.run_id = e.run_id),
                            'unknown'),
                   count(*),
                   coalesce(sum((e.data ->> 'total_tokens')::BIGINT), 0),
                   coalesce(sum((e.data ->> 'cost_usd')::NUMERIC), 0)
            FROM dockhand.run_events e
            WHERE e.threepl_id = %(threepl)s AND e.kind = 'model_call'
              AND e.at >= %(since)s AND e.at < %(end)s
            GROUP BY 1 ORDER BY 4 DESC
            """,
            p,
        ).fetchall()
        daily = conn.execute(
            """
            SELECT (ended_at AT TIME ZONE 'UTC')::DATE, sum(cost_usd)
            FROM dockhand.agent_runs
            WHERE threepl_id = %(threepl)s AND ended_at >= %(since)s AND ended_at < %(end)s
            GROUP BY 1 ORDER BY 1
            """,
            p,
        ).fetchall()
        # Exceptions are dated in the simulator's time, and every one is from after the reset
        volume = conn.execute(
            """
            SELECT (created_at AT TIME ZONE 'UTC')::DATE, type, count(*)
            FROM exceptions
            WHERE threepl_id = %(threepl)s
            GROUP BY 1, 2 ORDER BY 1, 2
            """,
            p,
        ).fetchall()
        stopped = conn.execute(
            """
            SELECT run_id, agent, subject, stop_reason, ended_at
            FROM dockhand.agent_runs
            WHERE threepl_id = %(threepl)s AND status = 'stopped'
              AND ended_at >= %(since)s AND ended_at < %(end)s
            ORDER BY ended_at DESC LIMIT 20
            """,
            p,
        ).fetchall()
    decided = {a: (n, ok, no) for a, n, ok, no in held}
    agents = []
    for agent, count, stops, tokens, cost in runs:
        n, ok, no = decided.get(agent, (0, 0, 0))
        agents.append(
            AgentLine(
                agent=agent,
                runs=count,
                stopped=stops,
                tokens=int(tokens),
                cost_usd=float(cost),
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
        budget_usd=float(budget[0]) if budget else None,
        spent_this_month_usd=float(spent),
        agents=agents,
        models=[
            ModelLine(model=m, calls=n, tokens=int(t), cost_usd=float(c)) for m, n, t, c in by_model
        ],
        daily_cost=[DayCost(day=d, cost_usd=float(c)) for d, c in daily],
        exception_volume=[DayVolume(day=d, type=t, count=n) for d, t, n in volume],
        stopped_runs=[
            StoppedRun(run_id=r[0] or "", agent=r[1], subject=r[2], stop_reason=r[3], ended_at=r[4])
            for r in stopped
        ],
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
    row = conn.execute(
        """
        SELECT r.request_number, r.requested_by, r.requested_at, o.result, o.briefing_number
        FROM dockhand.briefing_requests r
        LEFT JOIN dockhand.briefing_request_outcomes o USING (request_number)
        WHERE r.threepl_id = %s
        ORDER BY r.requested_at DESC, r.request_number DESC
        LIMIT 1
        """,
        (user.threepl_id,),
    ).fetchone()
    if row is None:
        return None
    return BriefingRequest(
        request_number=row[0],
        requested_by=row[1],
        requested_at=row[2],
        result=row[3],
        briefing_number=row[4],
    )


@router.get("/briefings")
def briefings(user: Staff, settings: SettingsDep) -> Briefings:
    with scoped_connection(settings.web_database_url, user) as conn:
        rows = conn.execute(
            """
            SELECT briefing_number, run_id, body, written_at FROM dockhand.briefings
            WHERE threepl_id = %s
              AND written_at >= (SELECT reset_at FROM simulator_clock WHERE id = 1)
            ORDER BY written_at DESC LIMIT 50
            """,
            (user.threepl_id,),
        ).fetchall()
        latest = _latest_request(conn, user)
    return Briefings(
        briefings=[
            BriefingSummary(
                briefing_number=r[0], run_id=r[1], headline=_headline(r[2]), written_at=r[3]
            )
            for r in rows
        ],
        latest_request=latest,
        can_request=allowed(user.role, "request_briefing"),
    )


@router.get("/briefings/{briefing_number}")
def briefing(briefing_number: str, user: Staff, settings: SettingsDep) -> Briefing:
    with scoped_connection(settings.web_database_url, user) as conn:
        row = conn.execute(
            """
            SELECT briefing_number, run_id, body, figures, findings, written_at
            FROM dockhand.briefings
            WHERE briefing_number = %s AND threepl_id = %s
              AND written_at >= (SELECT reset_at FROM simulator_clock WHERE id = 1)
            """,
            (briefing_number, user.threepl_id),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="No such briefing.")
    return Briefing(
        briefing_number=row[0],
        run_id=row[1],
        body=row[2],
        figures=row[3],
        findings=row[4],
        written_at=row[5],
    )


@router.post("/briefings/request", status_code=202)
def request_briefing(user: Requester, settings: SettingsDep) -> BriefingRequest:
    """Ask the worker for a new briefing. Refused while one is still being written, or when
    the 3PL has no AI budget left this month."""
    with scoped_connection(settings.web_database_url, user) as conn:
        budget = conn.execute(
            """
            SELECT b.monthly_usd - coalesce((
                SELECT sum(cost_usd) FROM dockhand.agent_runs a
                WHERE a.threepl_id = b.threepl_id
                  AND a.started_at >= date_trunc('month', now() AT TIME ZONE 'UTC')
                                      AT TIME ZONE 'UTC'), 0)
            FROM dockhand.ai_budgets b WHERE b.threepl_id = %s
            """,
            (user.threepl_id,),
        ).fetchone()
    if budget is None:
        raise HTTPException(status_code=409, detail="Your 3PL has no AI budget set.")
    if budget[0] <= 0:
        raise HTTPException(status_code=409, detail="This month's AI budget is used up.")
    with scoped_connection(settings.approver_database_url, user, read_only=False) as conn:
        # One request at a time per 3PL: two clicks at once wait for each other here, and the
        # second then sees the first as open. The insert policy refuses it too.
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (user.threepl_id,))
        open_request = conn.execute(
            """
            SELECT 1 FROM dockhand.briefing_requests r
            WHERE r.threepl_id = %s
              AND NOT EXISTS (SELECT FROM dockhand.briefing_request_outcomes o
                              WHERE o.request_number = r.request_number)
            """,
            (user.threepl_id,),
        ).fetchone()
        if open_request:
            raise HTTPException(status_code=409, detail="A briefing is already being written.")
        row = conn.execute(
            "INSERT INTO dockhand.briefing_requests (threepl_id, requested_by) "
            "VALUES (%s, %s) RETURNING request_number, requested_by, requested_at",
            (user.threepl_id, f"{user.name} ({user.user_number})"),
        ).fetchone()
    return BriefingRequest(
        request_number=row[0],
        requested_by=row[1],
        requested_at=row[2],
        result=None,
        briefing_number=None,
    )
