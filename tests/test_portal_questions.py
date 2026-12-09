"""Questions from the brand portal (Phase 5 step 3b, decision 0022).

A brand user asks; the question desk (dockhand_portal) adds it as a message; the worker
routes it through the supervisor; brand support drafts a reply that pauses for approval;
a person approves it in the console; the worker sends it; the portal shows it. Scripted
models play the agents.
"""

import psycopg
import pytest
from conftest import (
    TEST_APPROVER_DATABASE_URL,
    TEST_AUTH_DATABASE_URL,
    TEST_PASSWORD,
    TEST_PORTAL_DATABASE_URL,
    TEST_WEB_DATABASE_URL,
)
from fastapi.testclient import TestClient
from test_brand_support_agent import ScriptedModel, answer

from dockhand.accounts.store import User
from dockhand.api.db import scoped_connection
from dockhand.api.main import app
from dockhand.api.settings import Settings, get_settings
from dockhand.harness.conversation import ToolCall
from dockhand.runs.ledger import RunLedger
from dockhand.warehouse import catalog
from dockhand.worker.carry_on import (
    ROUTING_FAILED,
    carry_out_waiting,
    route_portal_questions,
    unrouted_portal_questions,
)

CSRF = {"X-Requested-With": "dockhand"}
REPLY = "Your order ships tomorrow morning."


@pytest.fixture
def portal(accounts, approvals):
    app.dependency_overrides[get_settings] = lambda: Settings(
        TEST_AUTH_DATABASE_URL,
        TEST_WEB_DATABASE_URL,
        TEST_APPROVER_DATABASE_URL,
        secure_cookies=False,
        portal_database_url=TEST_PORTAL_DATABASE_URL,
    )
    yield approvals
    app.dependency_overrides.clear()


def _client(email: str) -> TestClient:
    client = TestClient(app)
    response = client.post(
        "/api/auth/sign-in", json={"email": email, "password": TEST_PASSWORD}, headers=CSRF
    )
    assert response.status_code == 200
    return client


def _ask(client: TestClient, body: str = "When will my order ship?"):
    return client.post("/api/portal/questions", json={"body": body}, headers=CSRF)


def _status(client: TestClient, message_number: str) -> dict:
    listing = client.get("/api/portal/questions").json()
    return next(q for q in listing["questions"] if q["message_number"] == message_number)


def _route(portal, agent_conn, actor_conn, supervisor, specialist=None):
    queue = [supervisor] + ([specialist] if specialist else [])
    return route_portal_questions(
        agent_conn,
        RunLedger(portal.conn),
        lambda: queue.pop(0),
        knowledge=None,
        actor_conn=actor_conn,
        approvals=portal,
    )


def _brand_support_drafts():
    supervisor = ScriptedModel(
        [ToolCall("assign_brand_support", {"brief": "The brand asks when an order ships."})]
    )
    agent = ScriptedModel([ToolCall("send_reply", {"text": REPLY})])
    return supervisor, agent


# --- The whole way round -------------------------------------------------------------


def test_a_question_is_routed_drafted_approved_and_answered(portal, agent_conn, actor_conn):
    kettle = _client("kettle@brands.example")

    asked = _ask(kettle)

    assert asked.status_code == 202
    number = asked.json()["message_number"]
    assert asked.json()["asked_by"].startswith("Kettle team (USR-")
    assert _status(kettle, number)["status"] == "waiting"

    (done,) = _route(portal, agent_conn, actor_conn, *_brand_support_drafts())

    assert (done.message_number, done.outcome, done.agent) == (number, "assigned", "brand_support")
    assert _status(kettle, number)["status"] == "being_answered"
    assert unrouted_portal_questions(agent_conn) == []

    # A person at the 3PL approves the draft in the console; the worker sends it
    staff = _client("accounts@redclay.example")
    (approval,) = staff.get("/api/console/approvals?status=pending").json()
    assert approval["subject"] == number and approval["tool"] == "send_reply"
    decided = staff.post(
        f"/api/console/approvals/{approval['approval_number']}/decision",
        json={"decision": "approved", "note": ""},
        headers=CSRF,
    )
    assert decided.status_code == 202
    finish = ScriptedModel([answer("Replied.", topic="order", found=True)])
    carry_out_waiting(portal, finish, agent_conn, actor_conn)

    question = _status(kettle, number)
    assert (question["status"], question["reply"]) == ("answered", REPLY)


def test_a_rejected_draft_passes_the_question_to_the_team(portal, agent_conn, actor_conn):
    kettle = _client("kettle@brands.example")
    number = _ask(kettle).json()["message_number"]
    _route(portal, agent_conn, actor_conn, *_brand_support_drafts())
    staff = _client("accounts@redclay.example")
    (approval,) = staff.get("/api/console/approvals?status=pending").json()
    staff.post(
        f"/api/console/approvals/{approval['approval_number']}/decision",
        json={"decision": "rejected", "note": "We will call them."},
        headers=CSRF,
    )

    carry_out_waiting(portal, ScriptedModel([answer("Not sent.", topic="order")]), agent_conn,
                      actor_conn)  # fmt: skip

    question = _status(kettle, number)
    assert (question["status"], question["reply"]) == ("with_team", None)


def test_a_question_sent_to_a_person_is_with_the_team(portal, agent_conn, actor_conn):
    kettle = _client("kettle@brands.example")
    number = _ask(kettle, "Can we talk about our contract?").json()["message_number"]
    supervisor = ScriptedModel([ToolCall("route_to_person", {"reason": "A contract question."})])

    (done,) = _route(portal, agent_conn, actor_conn, supervisor)

    assert done.outcome == "person"
    assert _status(kettle, number)["status"] == "with_team"


def test_a_failed_routing_goes_to_a_person_and_is_not_retried(portal, agent_conn, actor_conn):
    _ask(_client("kettle@brands.example"))

    def broken():
        raise RuntimeError("model client missing")

    (done,) = route_portal_questions(
        agent_conn, RunLedger(portal.conn), broken, knowledge=None, actor_conn=actor_conn,
        approvals=portal,
    )  # fmt: skip

    assert (done.outcome, done.error) == ("person", "RuntimeError")
    reason = portal.conn.execute(
        "SELECT reason FROM dockhand.message_routes WHERE message_number = %s",
        (done.message_number,),
    ).fetchone()[0]
    assert reason == ROUTING_FAILED
    assert unrouted_portal_questions(agent_conn) == []


def test_the_worker_leaves_the_simulators_emails_alone(portal, warehouse_conn, agent_conn):
    warehouse_conn.execute(
        "INSERT INTO messages (threepl_id, brand_id, sender, body, received_at) "
        "VALUES (%s, 'kettle-ridge', 'brand', 'An email', now())",
        (catalog.THREEPL_ID,),
    )
    warehouse_conn.commit()

    assert unrouted_portal_questions(agent_conn) == []


# --- Limits --------------------------------------------------------------------------


def test_at_most_three_questions_wait_at_once(portal):
    kettle = _client("kettle@brands.example")
    for _ in range(3):
        assert _ask(kettle).status_code == 202

    refused = _ask(kettle)

    assert refused.status_code == 409 and "3 questions waiting" in refused.json()["detail"]
    listing = kettle.get("/api/portal/questions").json()
    assert (listing["waiting"], listing["can_ask"]) == (3, False)
    # Another brand has its own count
    assert _ask(_client("switch@brands.example")).status_code == 202


def test_at_most_ten_questions_a_day(portal, warehouse_conn):
    # Ten answered questions from the last day: none waiting, but the day is used up
    for i in range(10):
        number = warehouse_conn.execute(
            "INSERT INTO messages (threepl_id, brand_id, sender, body, received_at, source, "
            "asked_by) VALUES (%s, 'kettle-ridge', 'brand', %s, now(), 'portal', 'T') "
            "RETURNING message_number",
            (catalog.THREEPL_ID, f"Question {i}"),
        ).fetchone()[0]
        warehouse_conn.execute(
            "INSERT INTO dockhand.message_routes (message_number, threepl_id, brand_id, "
            "outcome, reason) VALUES (%s, %s, 'kettle-ridge', 'person', 'x')",
            (number, catalog.THREEPL_ID),
        )
    warehouse_conn.commit()
    kettle = _client("kettle@brands.example")

    refused = _ask(kettle)

    assert refused.status_code == 409 and "10 questions" in refused.json()["detail"]


@pytest.mark.parametrize("body", ["", "   ", "x" * 1001])
def test_an_empty_or_long_question_is_refused(portal, body):
    assert _ask(_client("kettle@brands.example"), body).status_code == 422


def test_staff_cannot_ask_and_the_header_is_required(portal):
    assert _ask(_client("admin@redclay.example")).status_code == 403
    kettle = _client("kettle@brands.example")
    no_header = kettle.post("/api/portal/questions", json={"body": "Hi"})
    assert no_header.status_code == 403


# --- What a brand can see ------------------------------------------------------------


def test_a_brand_sees_only_its_own_questions_and_replies(portal, agent_conn, actor_conn):
    kettle, switch = _client("kettle@brands.example"), _client("switch@brands.example")
    mine = _ask(kettle, "Kettle's question").json()["message_number"]
    _ask(switch, "Switchgrass's question")

    numbers = [q["message_number"] for q in kettle.get("/api/portal/questions").json()["questions"]]

    assert numbers == [mine]
    assert _client("tide@brands.example").get("/api/portal/questions").json()["questions"] == []


def test_the_supervisors_brief_and_reason_stay_inside_the_3pl(portal):
    brand = User("USR-000000", "t@t.example", "T", catalog.THREEPL_ID, "kettle-ridge",
                 "brand_user")  # fmt: skip
    for column in ("brief", "reason"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with scoped_connection(TEST_WEB_DATABASE_URL, brand) as conn:
                conn.execute(
                    psycopg.sql.SQL("SELECT {} FROM dockhand.message_routes").format(
                        psycopg.sql.Identifier(column)
                    )
                )


# --- The question desk, directly -----------------------------------------------------


def _brand_user(brand: str, threepl: str = catalog.THREEPL_ID, role: str = "brand_user"):
    return User("USR-000000", "t@t.example", "T", threepl, brand, role)


def _insert(user: User, brand: str, body: str = "Hello", source: str = "portal"):
    with scoped_connection(TEST_PORTAL_DATABASE_URL, user, read_only=False) as desk:
        desk.execute(
            "INSERT INTO messages (threepl_id, brand_id, sender, body, received_at, source, "
            "asked_by) VALUES (%s, %s, 'brand', %s, now(), %s, 'T')",
            (user.threepl_id, brand, body, source),
        )


def test_the_desk_adds_a_question_only_for_the_signed_in_brand(portal):
    _insert(_brand_user("kettle-ridge"), "kettle-ridge")

    refused = [
        (_brand_user("kettle-ridge"), "switchgrass", "Hello", "portal"),  # another brand
        (_brand_user(None, role="admin"), "kettle-ridge", "Hello", "portal"),  # staff ('*')
        (_brand_user("kettle-ridge"), "kettle-ridge", "Hello", "simulator"),  # not a portal one
        (_brand_user("kettle-ridge"), "kettle-ridge", "x" * 1001, "portal"),  # too long
    ]
    for user, brand, body, source in refused:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _insert(user, brand, body, source)


def test_the_desk_stops_at_ten_a_day_even_without_the_api(portal):
    kettle = _brand_user("kettle-ridge")
    for _ in range(10):
        _insert(kettle, "kettle-ridge")

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        _insert(kettle, "kettle-ridge")


def test_the_desk_can_only_add_questions(portal):
    with psycopg.connect(TEST_PORTAL_DATABASE_URL) as conn:
        for query in (
            "INSERT INTO warehouse.messages (threepl_id, brand_id, sender, body, received_at, "
            "source, asked_by, asked_at) VALUES ('red-clay', 'kettle-ridge', 'brand', 'x', now(), "
            "'portal', 'T', now() - interval '2 days')",  # cannot backdate the daily limit
            "UPDATE warehouse.messages SET body = 'x'",
            "DELETE FROM warehouse.messages",
            "SELECT body FROM warehouse.messages",
            "SELECT * FROM warehouse.orders",
            "SELECT * FROM dockhand.brand_replies",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(query)
            conn.rollback()
