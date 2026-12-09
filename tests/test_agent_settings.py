"""Tenant admin, agent settings (Phase 5 step 4b, decision 0023).

An admin switches the four automatic actions, sets the approval limit and the AI budget.
The caps ($1,000, $25 a month, $1 and 10 turns a run) hold in the database for every
connection; every change is logged; the harness reads the new numbers on its next run.
"""

import re
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from conftest import (
    TEST_APPROVER_DATABASE_URL,
    TEST_AUTH_DATABASE_URL,
    TEST_PASSWORD,
    TEST_TENANT_ADMIN_DATABASE_URL,
    TEST_WEB_DATABASE_URL,
)
from fastapi.testclient import TestClient

from dockhand.accounts import agent_settings
from dockhand.accounts.store import User
from dockhand.api.admin import admin_desk
from dockhand.api.main import app
from dockhand.api.settings import Settings, get_settings
from dockhand.approvals.store import load_settings
from dockhand.warehouse import catalog

CSRF = {"X-Requested-With": "dockhand"}
SETTINGS = Settings(
    TEST_AUTH_DATABASE_URL,
    TEST_WEB_DATABASE_URL,
    TEST_APPROVER_DATABASE_URL,
    secure_cookies=False,
    admin_database_url=TEST_TENANT_ADMIN_DATABASE_URL,
)


@pytest.fixture
def admin_api(accounts, approvals):
    app.dependency_overrides[get_settings] = lambda: SETTINGS
    yield approvals
    app.dependency_overrides.clear()


def _sign_in(email: str) -> TestClient:
    client = TestClient(app)
    response = client.post(
        "/api/auth/sign-in", json={"email": email, "password": TEST_PASSWORD}, headers=CSRF
    )
    assert response.status_code == 200
    return client


def _patch(client: TestClient, **body):
    return client.patch("/api/admin/agent-settings", json=body, headers=CSRF)


def test_an_admin_sees_the_3pls_settings_and_the_caps(admin_api):
    found = _sign_in("admin@redclay.example").get("/api/admin/agent-settings").json()

    assert found["actions"] == {
        "request_recount": True,
        "create_adjustment": True,
        "record_damage": True,
        "escalate": True,
    }
    assert found["approval_limit_cents"] == 20_000
    assert (Decimal(found["monthly_usd"]), Decimal(found["run_max_usd"])) == (5, Decimal("0.2"))
    assert found["run_max_turns"] == 5
    assert (found["max_approval_limit_cents"], Decimal(found["max_monthly_usd"])) == (100_000, 25)


def test_changes_reach_the_harness_on_its_next_run(admin_api):
    rosa = _sign_in("admin@redclay.example")

    changed = _patch(
        rosa,
        actions={"create_adjustment": False},
        approval_limit_cents=50_000,
        monthly_usd="12.50",
        run_max_usd="0.40",
        run_max_turns=8,
    )

    assert changed.status_code == 200, changed.text
    harness = load_settings(admin_api.conn, catalog.THREEPL_ID)  # as the recorder reads it
    assert "create_adjustment" not in harness.enabled_actions
    assert "request_recount" in harness.enabled_actions
    assert harness.limits_cents["auto_adjust_limit"] == 50_000
    budget = admin_api.conn.execute(
        "SELECT monthly_usd, run_max_usd, run_max_turns, run_max_tokens FROM dockhand.ai_budgets"
    ).fetchone()
    assert budget == (Decimal("12.50"), Decimal("0.40"), 8, 60_000)  # tokens untouched


def test_every_change_is_logged_and_unchanged_values_are_not(admin_api):
    rosa = _sign_in("admin@redclay.example")

    _patch(rosa, actions={"escalate": False, "request_recount": True}, monthly_usd="5.00")
    _patch(rosa, approval_limit_cents=0, run_max_turns=10)

    log = [(c["subject"], c["field"], c["old_value"], c["new_value"])
           for c in reversed(rosa.get("/api/admin/changes").json())]  # fmt: skip
    assert log == [
        ("escalate", "action", "on", "off"),
        ("auto_adjust_limit", "limit", "$200.00", "$0.00"),
        ("run_max_turns", "budget", "5", "10"),
    ]


@pytest.mark.parametrize(
    "body",
    [
        {"approval_limit_cents": 100_001},
        {"approval_limit_cents": -1},
        {"monthly_usd": "25.01"},
        {"monthly_usd": "-1"},
        {"run_max_usd": "1.01"},
        {"run_max_usd": "0"},
        {"run_max_turns": 11},
        {"run_max_turns": 0},
        {"actions": {"assign_agent": False}},  # routing stays on
        {"actions": {"delete_everything": True}},
    ],
)
def test_values_over_the_caps_are_refused(admin_api, body):
    rosa = _sign_in("admin@redclay.example")

    assert _patch(rosa, **body).status_code == 422
    assert rosa.get("/api/admin/changes").json() == []


def test_the_caps_themselves_are_allowed(admin_api):
    rosa = _sign_in("admin@redclay.example")

    response = _patch(
        rosa, approval_limit_cents=100_000, monthly_usd="25", run_max_usd="1", run_max_turns=10
    )

    assert response.status_code == 200


def test_only_admins_may_change_agent_settings(admin_api):
    for email in ("supervisor@redclay.example", "accounts@redclay.example"):
        client = _sign_in(email)
        assert client.get("/api/admin/agent-settings").status_code == 403
        assert _patch(client, monthly_usd="25").status_code == 403


def test_a_3pl_without_agents_has_no_settings(admin_api):
    hana = _sign_in("admin@harborpoint.example")

    assert hana.get("/api/admin/agent-settings").json() is None
    assert _patch(hana, monthly_usd="10").status_code == 404


# --- The database's own walls ------------------------------------------------------------


def _admin(conn, email: str) -> User:
    row = conn.execute(
        "SELECT user_number, email, name, threepl_id, brand_id, role FROM accounts.users "
        "WHERE email = %s",
        (email,),
    ).fetchone()
    return User(*row)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE dockhand.ai_budgets SET monthly_usd = 25.01",
        "UPDATE dockhand.ai_budgets SET run_max_usd = 1.50",
        "UPDATE dockhand.ai_budgets SET run_max_turns = 50",
        "UPDATE dockhand.action_limits SET limit_cents = 100001",
    ],
)
def test_the_database_refuses_values_over_the_caps(accounts, approvals, statement):
    rosa = _admin(accounts, "admin@redclay.example")
    with pytest.raises(psycopg.errors.CheckViolation), admin_desk(SETTINGS, rosa) as desk:
        desk.execute(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE dockhand.ai_budgets SET run_max_tokens = 999999",  # not the admin's to set
        "UPDATE dockhand.ai_budgets SET resume_max_usd = 1",
        "UPDATE dockhand.action_settings SET tool = 'escalate'",
        "DELETE FROM dockhand.action_settings",
        "SELECT * FROM dockhand.approval_requests",
        "SELECT * FROM dockhand.agent_runs",
    ],
)
def test_the_admin_desk_has_no_other_access(accounts, approvals, statement):
    rosa = _admin(accounts, "admin@redclay.example")
    with pytest.raises(psycopg.errors.InsufficientPrivilege), admin_desk(SETTINGS, rosa) as desk:
        desk.execute(statement)


def test_the_admin_desk_cannot_switch_routing_or_another_3pls_settings(accounts, approvals):
    rosa = _admin(accounts, "admin@redclay.example")
    # The row is visible, but the changed row fails the policy's check
    with pytest.raises(psycopg.errors.InsufficientPrivilege), admin_desk(SETTINGS, rosa) as desk:
        desk.execute(
            "UPDATE dockhand.action_settings SET enabled = false WHERE tool = 'assign_agent'"
        )
    with pytest.raises(psycopg.errors.InsufficientPrivilege), admin_desk(SETTINGS, rosa) as desk:
        desk.execute(
            "INSERT INTO dockhand.action_settings (threepl_id, tool, enabled) "
            "VALUES (%s, 'create_adjustment', true)",
            (catalog.OTHER_THREEPL_ID,),
        )


def test_the_database_list_of_actions_matches_the_code():
    schema = Path("src/dockhand/approvals/schema.sql").read_text(encoding="utf-8")
    listed = re.search(r"tool IN \(([^)]*)\)", schema).group(1)
    assert tuple(re.findall(r"'(\w+)'", listed)) == agent_settings.ADJUSTABLE_ACTIONS
