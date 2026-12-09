"""The operations console's API and the worker that carries out its decisions
(Phase 5 step 2a, decision 0020).

A real inventory run pauses on a $1,068 adjustment (the paused_run fixture from
test_state.py). The console shows it, a supervisor approves it over HTTP, and the worker
runs the call and carries on the run with a scripted model.
"""

import psycopg
import pytest
from conftest import (
    TEST_APPROVER_DATABASE_URL,
    TEST_AUTH_DATABASE_URL,
    TEST_PASSWORD,
    TEST_WEB_DATABASE_URL,
)
from fastapi.testclient import TestClient
from test_state import ScriptedModel, on_hand
from test_state import paused_run as paused_run  # noqa: F401 - a fixture, used by name

from dockhand.accounts.store import User
from dockhand.api.db import scoped_connection
from dockhand.api.main import app
from dockhand.api.settings import Settings, get_settings
from dockhand.harness.conversation import FinalAnswer
from dockhand.warehouse import catalog
from dockhand.worker.carry_on import carry_out_waiting, try_lock, waiting

CSRF = {"X-Requested-With": "dockhand"}


@pytest.fixture
def console(accounts, paused_run):  # noqa: F811 - the fixture imported above
    # The console counts only runs that ended after the warehouse's last reset. The reset
    # time comes from the database's clock and a run's end time from this computer's, and
    # here the run ends milliseconds after the reset, so a small difference between the two
    # clocks could hide it. Move the reset a minute back.
    accounts.execute("UPDATE simulator_clock SET reset_at = reset_at - interval '1 minute'")
    accounts.commit()
    app.dependency_overrides[get_settings] = lambda: Settings(
        TEST_AUTH_DATABASE_URL,
        TEST_WEB_DATABASE_URL,
        TEST_APPROVER_DATABASE_URL,
        secure_cookies=False,
    )
    yield paused_run
    app.dependency_overrides.clear()


def _client(email: str) -> TestClient:
    client = TestClient(app)
    response = client.post(
        "/api/auth/sign-in", json={"email": email, "password": TEST_PASSWORD}, headers=CSRF
    )
    assert response.status_code == 200
    return client


def _decide(client: TestClient, decision: str = "approved", note: str = ""):
    return client.post(
        "/api/console/approvals/APR-000001/decision",
        json={"decision": decision, "note": note},
        headers=CSRF,
    )


def test_the_queue_shows_the_exception_waiting_for_a_person(console):
    rows = _client("supervisor@redclay.example").get("/api/console/exceptions").json()

    (row,) = [r for r in rows if r["pending_approval"] == "APR-000001"]
    assert row["state"] == "waiting_for_person"
    assert (row["agent"], row["run_status"], row["run_id"]) == (
        "inventory",
        "paused",
        console.run_id,
    )


def test_the_detail_shows_the_runs_and_the_approval(console):
    rows = _client("viewer@redclay.example").get("/api/console/exceptions").json()
    number = next(r["exception_number"] for r in rows if r["pending_approval"])

    detail = _client("viewer@redclay.example").get(f"/api/console/exceptions/{number}").json()

    assert [r["status"] for r in detail["runs"]] == ["paused"]
    assert detail["approvals"][0]["approval_number"] == "APR-000001"
    assert detail["approvals"][0]["can_decide"] is False  # a viewer decides nothing


def test_the_approval_shows_what_the_agent_looked_up(console):
    detail = _client("supervisor@redclay.example").get("/api/console/approvals/APR-000001")

    body = detail.json()
    assert body["approval"]["progress"] == "pending"
    assert body["approval"]["can_decide"] is True
    assert body["tool_input"]["change"] == -12
    assert [e["tool"] for e in body["evidence"]] == ["get_inventory"]


def test_a_supervisor_approves_and_the_worker_carries_it_out(
    console, warehouse_conn, agent_conn, actor_conn, approvals
):
    client = _client("supervisor@redclay.example")

    response = _decide(client, note="Counted twice")

    assert response.status_code == 202
    assert response.json()["progress"] == "carrying_out"
    assert response.json()["decided_by"].startswith("Sam (USR-")
    assert on_hand(warehouse_conn) == 40  # the web app changed nothing in the warehouse
    assert waiting(approvals.conn) == ["APR-000001"]

    model = ScriptedModel([FinalAnswer("Adjusted after approval.", {"action_status": "done"})])
    (done,) = carry_out_waiting(approvals, model, agent_conn, actor_conn)

    assert done.error is None and '"on_hand_after": 28' in done.outcome
    assert done.resumed.status == "completed"
    assert on_hand(warehouse_conn) == 28
    assert waiting(approvals.conn) == []
    after = client.get("/api/console/approvals/APR-000001").json()
    assert after["approval"]["progress"] == "done"
    assert after["answer_after"] == "Adjusted after approval."


def test_a_rejection_is_carried_out_without_running_anything(
    console, warehouse_conn, agent_conn, actor_conn, approvals
):
    assert _decide(_client("supervisor@redclay.example"), "rejected").status_code == 202

    model = ScriptedModel([FinalAnswer("Rejected; recount first.")])
    (done,) = carry_out_waiting(approvals, model, agent_conn, actor_conn)

    assert done.outcome is None and done.resumed.answer == "Rejected; recount first."
    assert model.tools_offered == [[]]
    assert on_hand(warehouse_conn) == 40


@pytest.mark.parametrize(
    ("email", "status"),
    [
        ("accounts@redclay.example", 403),  # account managers decide brand matters only
        ("viewer@redclay.example", 403),
        ("admin@harborpoint.example", 404),  # another 3PL cannot even see it
    ],
)
def test_only_the_right_role_at_the_right_3pl_may_decide(console, email, status):
    assert _decide(_client(email)).status_code == status


def test_brand_users_cannot_use_the_console(console):
    client = _client("kettle@brands.example")

    assert client.get("/api/console/exceptions").status_code == 403
    assert client.get("/api/console/approvals").status_code == 403


def test_a_request_is_decided_once(console):
    client = _client("admin@redclay.example")

    assert _decide(client).status_code == 202
    assert _decide(client, "rejected").status_code == 409


def test_another_3pl_sees_none_of_the_queue(console):
    client = _client("admin@harborpoint.example")

    assert client.get("/api/console/approvals").json() == []
    assert client.get("/api/console/exceptions").json() == []
    assert client.get("/api/console/approvals/APR-000001").status_code == 404


def _staff(threepl: str) -> User:
    return User("USR-000000", "t@t.example", "T", threepl, None, "admin")


def test_the_decision_desk_cannot_decide_another_3pls_request_even_directly(console):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):  # row-level security
        with scoped_connection(
            TEST_APPROVER_DATABASE_URL, _staff(catalog.OTHER_THREEPL_ID), read_only=False
        ) as conn:
            conn.execute(
                "INSERT INTO dockhand.approval_decisions (approval_number, decision, "
                "decided_by) VALUES ('APR-000001', 'approved', 'Hana')"
            )


def test_the_decision_desk_can_only_add_decisions(console):
    with psycopg.connect(TEST_APPROVER_DATABASE_URL) as conn:
        for query in (
            "INSERT INTO dockhand.approval_outcomes (approval_number, result) "
            "VALUES ('APR-000001', 'x')",
            "UPDATE dockhand.approval_decisions SET decision = 'approved'",
            "DELETE FROM dockhand.approval_requests",
            "SELECT * FROM warehouse.inventory",
            "SELECT * FROM dockhand.run_checkpoints",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(query)
            conn.rollback()


def test_runs_and_events_are_walled_too(console):
    def count(threepl: str, table: str) -> int:
        with scoped_connection(TEST_WEB_DATABASE_URL, _staff(threepl)) as conn:
            query = psycopg.sql.SQL("SELECT count(*) FROM dockhand.{}").format(
                psycopg.sql.Identifier(table)
            )
            return conn.execute(query).fetchone()[0]

    for table in ("agent_runs", "run_events", "approval_requests"):
        assert count(catalog.THREEPL_ID, table) > 0
        assert count(catalog.OTHER_THREEPL_ID, table) == 0


def test_only_one_worker_runs_at_a_time(approvals, test_database):
    from conftest import TEST_RECORDER_DATABASE_URL

    with (
        psycopg.connect(TEST_RECORDER_DATABASE_URL, autocommit=True) as first,
        psycopg.connect(TEST_RECORDER_DATABASE_URL, autocommit=True) as second,
    ):
        assert try_lock(first)
        assert not try_lock(second)
