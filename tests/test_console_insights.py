"""The operations console's audit trail, dashboards and briefings (Phase 5 step 2b,
decision 0021).

The run is the same paused inventory run as test_console_api.py: it gives the trail, the
dashboard and the approvals something to show. Briefings are asked for over HTTP and
written by the worker with a scripted model.
"""

import psycopg
import pytest
from conftest import TEST_APPROVER_DATABASE_URL, TEST_WEB_DATABASE_URL
from test_briefing_agent import briefing_model
from test_console_api import _client, _staff
from test_console_api import console as console  # noqa: F401 - a fixture, used by name
from test_state import paused_run as paused_run  # noqa: F401 - a fixture, used by name

from dockhand.api.db import scoped_connection
from dockhand.briefing.store import reset_briefings
from dockhand.harness.conversation import ToolCall
from dockhand.warehouse import catalog
from dockhand.worker.carry_on import open_briefing_requests, write_requested_briefings

CSRF = {"X-Requested-With": "dockhand"}


@pytest.fixture
def insights(console, warehouse_conn):  # noqa: F811 - the fixture imported above
    reset_briefings(warehouse_conn)
    warehouse_conn.commit()
    return console


# --- Audit trail ---------------------------------------------------------------------


def test_the_runs_list_shows_the_paused_run(insights):
    rows = _client("viewer@redclay.example").get("/api/console/runs").json()

    (row,) = [r for r in rows if r["run_id"] == insights.run_id]
    assert (row["agent"], row["status"], row["parts"]) == ("inventory", "paused", 1)


def test_the_trace_shows_every_step_in_order(insights):
    trace = _client("viewer@redclay.example").get(f"/api/console/runs/{insights.run_id}").json()

    kinds = [e["kind"] for e in trace["events"]]
    assert kinds[0] == "run_started"
    assert "approval_requested" in kinds and kinds[-1] == "run_paused"
    assert [e["seq"] for e in trace["events"]] == sorted(e["seq"] for e in trace["events"])
    assert trace["agent"] == "inventory" and trace["model"]
    assert trace["instructions_version"] and trace["policy_version"]


def test_the_instructions_behind_a_version_can_be_read(insights):
    client = _client("viewer@redclay.example")
    version = client.get(f"/api/console/runs/{insights.run_id}").json()["instructions_version"]

    text = client.get(f"/api/console/instructions/{version}").json()

    assert text["agent"] == "inventory" and len(text["instructions"]) > 100
    assert client.get("/api/console/instructions/nope").status_code == 404


def test_another_3pl_cannot_see_the_trace(insights):
    client = _client("admin@harborpoint.example")

    assert client.get(f"/api/console/runs/{insights.run_id}").status_code == 404
    assert client.get("/api/console/runs").json() == []


def test_brand_users_cannot_see_traces(insights):
    client = _client("kettle@brands.example")

    assert client.get(f"/api/console/runs/{insights.run_id}").status_code == 403
    assert client.get("/api/console/dashboard").status_code == 403
    assert client.get("/api/console/briefings").status_code == 403


# --- Dashboards ----------------------------------------------------------------------


def test_the_dashboard_counts_cost_held_actions_and_volume(insights):
    board = _client("viewer@redclay.example").get("/api/console/dashboard").json()

    (line,) = [a for a in board["agents"] if a["agent"] == "inventory"]
    assert line["runs"] == 1 and line["actions_held"] == 1
    assert line["override_rate_pct"] is None  # nothing decided yet
    assert board["budget_usd"] > 0
    assert board["spent_this_month_usd"] == pytest.approx(line["cost_usd"])
    assert board["month"] in board["months"]
    assert sum(v["count"] for v in board["exception_volume"]) >= 1
    # Cost by model (decision 0027): the run's model calls, under the model that made them
    assert sum(m["calls"] for m in board["models"]) >= 1
    assert sum(m["cost_usd"] for m in board["models"]) == pytest.approx(line["cost_usd"])


def test_a_rejection_shows_as_an_override(insights):
    client = _client("supervisor@redclay.example")
    client.post(
        "/api/console/approvals/APR-000001/decision",
        json={"decision": "rejected", "note": "No"},
        headers=CSRF,
    )

    board = client.get("/api/console/dashboard").json()

    (line,) = [a for a in board["agents"] if a["agent"] == "inventory"]
    assert (line["rejected"], line["override_rate_pct"]) == (1, 100.0)


def test_a_bad_month_is_refused(insights):
    client = _client("viewer@redclay.example")

    assert client.get("/api/console/dashboard?month=2026-13").status_code == 422
    assert client.get("/api/console/dashboard?month=x' OR 1=1").status_code == 422


def test_another_3pl_sees_an_empty_dashboard(insights):
    got = _client("admin@harborpoint.example").get("/api/console/dashboard")
    assert got.status_code == 200, got.text
    board = got.json()

    assert board["agents"] == [] and board["exception_volume"] == []
    assert board["models"] == []
    assert board["budget_usd"] is None and board["spent_this_month_usd"] == 0


# --- Briefings -----------------------------------------------------------------------


def test_a_supervisor_asks_and_the_worker_writes_the_briefing(insights, approvals, agent_conn):
    client = _client("supervisor@redclay.example")

    response = client.post("/api/console/briefings/request", headers=CSRF)

    assert response.status_code == 202
    assert response.json()["requested_by"].startswith("Sam (USR-")
    listing = client.get("/api/console/briefings").json()
    assert listing["latest_request"]["result"] is None and listing["can_request"]

    (done,) = write_requested_briefings(approvals.conn, briefing_model(), agent_conn)

    assert done.briefing_number == "BRF-000001"
    listing = client.get("/api/console/briefings").json()
    assert listing["latest_request"]["briefing_number"] == "BRF-000001"
    (summary,) = listing["briefings"]
    assert summary["headline"].startswith("Headline: one carrier claim")
    detail = client.get("/api/console/briefings/BRF-000001").json()
    assert "get_open_exceptions" in detail["figures"]
    assert open_briefing_requests(approvals.conn) == []


def test_only_one_request_is_open_at_a_time(insights):
    client = _client("admin@redclay.example")

    assert client.post("/api/console/briefings/request", headers=CSRF).status_code == 202
    assert client.post("/api/console/briefings/request", headers=CSRF).status_code == 409


def test_a_run_that_does_not_finish_is_recorded_as_not_saved(insights, approvals, agent_conn):
    client = _client("admin@redclay.example")
    client.post("/api/console/briefings/request", headers=CSRF)
    model = type(briefing_model())([ToolCall("get_metrics", {})] * 10)

    (done,) = write_requested_briefings(approvals.conn, model, agent_conn)

    assert done.briefing_number is None and done.result.startswith("Not saved")
    # The request is finished, so a new one may be made
    assert client.post("/api/console/briefings/request", headers=CSRF).status_code == 202


@pytest.mark.parametrize(
    ("email", "status"),
    [("viewer@redclay.example", 403), ("accounts@redclay.example", 403)],
)
def test_only_admins_and_supervisors_may_ask(insights, email, status):
    client = _client(email)

    assert client.post("/api/console/briefings/request", headers=CSRF).status_code == status
    assert client.get("/api/console/briefings").json()["can_request"] is False


def test_a_3pl_without_a_budget_cannot_ask(insights):
    client = _client("admin@harborpoint.example")

    assert client.post("/api/console/briefings/request", headers=CSRF).status_code == 409


def test_the_request_needs_the_csrf_header(insights):
    client = _client("admin@redclay.example")

    assert client.post("/api/console/briefings/request").status_code == 403


def test_the_decision_desk_cannot_ask_for_another_3pl_or_twice_even_directly(insights):
    def ask(threepl: str):
        with scoped_connection(
            TEST_APPROVER_DATABASE_URL, _staff(threepl), read_only=False
        ) as conn:
            conn.execute(
                "INSERT INTO dockhand.briefing_requests (threepl_id, requested_by) "
                "VALUES (%s, 'T')",
                (catalog.THREEPL_ID,),
            )

    with pytest.raises(psycopg.errors.InsufficientPrivilege):  # row-level security
        ask(catalog.OTHER_THREEPL_ID)
    ask(catalog.THREEPL_ID)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):  # one open request
        ask(catalog.THREEPL_ID)


def test_the_decision_desk_cannot_write_outcomes_or_briefings(insights):
    with psycopg.connect(TEST_APPROVER_DATABASE_URL) as conn:
        for query in (
            "INSERT INTO dockhand.briefing_request_outcomes (request_number, result) "
            "VALUES ('BRQ-000001', 'x')",
            "DELETE FROM dockhand.briefing_requests",
            "SELECT * FROM dockhand.briefings",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(query)
            conn.rollback()


def test_briefings_and_budgets_are_walled(insights, approvals, agent_conn):
    _client("admin@redclay.example").post("/api/console/briefings/request", headers=CSRF)
    write_requested_briefings(approvals.conn, briefing_model(), agent_conn)

    def count(threepl: str, table: str) -> int:
        with scoped_connection(TEST_WEB_DATABASE_URL, _staff(threepl)) as conn:
            query = psycopg.sql.SQL("SELECT count(*) FROM dockhand.{}").format(
                psycopg.sql.Identifier(table)
            )
            return conn.execute(query).fetchone()[0]

    for table in ("briefings", "briefing_requests", "briefing_request_outcomes", "ai_budgets"):
        assert count(catalog.THREEPL_ID, table) == 1
        assert count(catalog.OTHER_THREEPL_ID, table) == 0


def test_the_briefing_reset_can_run_again_with_requests_saved(insights, warehouse_conn):
    _client("admin@redclay.example").post("/api/console/briefings/request", headers=CSRF)

    reset_briefings(warehouse_conn)

    assert (
        warehouse_conn.execute("SELECT count(*) FROM dockhand.briefing_requests").fetchone()[0] == 0
    )
