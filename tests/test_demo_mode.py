"""The public live demo: one-click entry and read-only demo mode (Phase 5 step 7,
decision 0026)."""

import pytest
from conftest import (
    TEST_APPROVER_DATABASE_URL,
    TEST_AUTH_DATABASE_URL,
    TEST_PASSWORD,
    TEST_PUBLIC_DATABASE_URL,
    TEST_TENANT_ADMIN_DATABASE_URL,
    TEST_WEB_DATABASE_URL,
)
from fastapi.testclient import TestClient

from dockhand.accounts import store
from dockhand.api.main import DEMO_REFUSAL, app
from dockhand.api.settings import Settings, get_settings
from dockhand.warehouse import catalog

CSRF = {"X-Requested-With": "dockhand"}


def _settings(demo_mode: bool) -> Settings:
    return Settings(
        TEST_AUTH_DATABASE_URL,
        TEST_WEB_DATABASE_URL,
        TEST_APPROVER_DATABASE_URL,
        secure_cookies=False,
        admin_database_url=TEST_TENANT_ADMIN_DATABASE_URL,
        public_database_url=TEST_PUBLIC_DATABASE_URL,
        demo_mode=demo_mode,
    )


@pytest.fixture
def demo(accounts, approvals, sales):
    """The API in demo mode, with the brand login the demo's brand button uses."""
    store.add_user(
        accounts,
        email="kettle-ridge@brands.example",
        name="Kettle Ridge Coffee team",
        password=TEST_PASSWORD,
        threepl_id=catalog.THREEPL_ID,
        role="brand_user",
        brand_id="kettle-ridge",
    )
    app.dependency_overrides[get_settings] = lambda: _settings(demo_mode=True)
    yield accounts
    app.dependency_overrides.clear()


@pytest.fixture
def not_demo(accounts, approvals, sales):
    app.dependency_overrides[get_settings] = lambda: _settings(demo_mode=False)
    yield accounts
    app.dependency_overrides.clear()


def _enter(role: str) -> TestClient:
    client = TestClient(app)
    response = client.post("/api/demo/enter", json={"role": role}, headers=CSRF)
    assert response.status_code == 200, response.text
    return client


# --- Entering the demo ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("role", "email", "user_role"),
    [
        ("supervisor", "supervisor@redclay.example", "supervisor"),
        ("admin", "admin@redclay.example", "admin"),
        ("brand", "kettle-ridge@brands.example", "brand_user"),
    ],
)
def test_one_click_signs_in_to_the_roles_demo_login(demo, role, email, user_role):
    me = _enter(role).get("/api/me").json()
    assert (me["email"], me["role"], me["demo_mode"]) == (email, user_role, True)


def test_a_visitor_can_only_pick_a_role_not_an_email(demo):
    client = TestClient(app)
    for body in ({"role": "viewer"}, {"role": "admin@harborpoint.example"}, {}):
        assert client.post("/api/demo/enter", json=body, headers=CSRF).status_code == 422


def test_the_demo_says_whether_it_is_on(demo):
    assert TestClient(app).get("/api/demo").json() == {"enabled": True}


def test_without_demo_mode_there_is_no_way_in(not_demo):
    client = TestClient(app)
    assert client.get("/api/demo").json() == {"enabled": False}
    response = client.post("/api/demo/enter", json={"role": "admin"}, headers=CSRF)
    assert response.status_code == 404
    assert "dockhand_session" not in response.cookies


def test_demo_sessions_are_capped_per_hour(demo, monkeypatch):
    monkeypatch.setattr(store, "MAX_DEMO_SESSIONS_PER_HOUR", 1)
    _enter("supervisor")
    response = TestClient(app).post("/api/demo/enter", json={"role": "admin"}, headers=CSRF)
    assert response.status_code == 429


def test_a_disabled_demo_login_cannot_be_entered(demo):
    store.disable_user(demo, "admin@redclay.example")
    response = TestClient(app).post("/api/demo/enter", json={"role": "admin"}, headers=CSRF)
    assert response.status_code == 503


# --- Nothing can be changed -------------------------------------------------------------


@pytest.mark.parametrize(
    ("role", "method", "path", "body"),
    [
        ("supervisor", "post", "/api/console/approvals/APR-000001/decision", {"approve": True}),
        ("supervisor", "post", "/api/console/briefings/request", {}),
        ("brand", "post", "/api/portal/questions", {"body": "Where is my order?"}),
        ("admin", "post", "/api/admin/users", {"email": "x@redclay.example"}),
        ("admin", "patch", "/api/admin/agent-settings", {"monthly_usd": 25}),
        ("admin", "post", "/api/admin/billing/plan", {"plan_id": "scale"}),
        ("admin", "post", "/api/auth/change-password", {"current_password": "a"}),
    ],
)
def test_every_change_is_refused_in_the_demo(demo, role, method, path, body):
    response = getattr(_enter(role), method)(path, json=body, headers=CSRF)
    assert response.status_code == 403
    assert response.json() == {"detail": DEMO_REFUSAL}


def test_password_sign_in_is_off_in_the_demo(demo):
    response = TestClient(app).post(
        "/api/auth/sign-in",
        json={"email": "admin@redclay.example", "password": TEST_PASSWORD},
        headers=CSRF,
    )
    assert response.status_code == 403


def test_reading_signing_out_and_requesting_a_demo_still_work(demo):
    client = _enter("supervisor")
    assert client.get("/api/console/approvals?status=all").status_code == 200
    form = {
        "name": "Lena",
        "email": "lena@lakeside.example",
        "company": "Lakeside",
        "warehouses": 1,
    }
    assert client.post("/api/demo-requests", json=form, headers=CSRF).status_code == 202
    assert client.post("/api/auth/sign-out", headers=CSRF).status_code == 204
    assert client.get("/api/me").status_code == 401


def test_changes_still_need_the_csrf_header_in_the_demo(demo):
    response = TestClient(app).post("/api/demo/enter", json={"role": "admin"})
    assert response.status_code == 403
    assert response.json() != {"detail": DEMO_REFUSAL}


def test_no_write_route_is_left_open_in_the_demo(demo):
    """Every route that changes something is refused, apart from the three allowed ones, so a
    route added later cannot slip past demo mode."""
    from dockhand.api.main import DEMO_ALLOWED_CHANGES

    client = TestClient(app)
    checked = 0
    # The API's own list of its routes and methods (its OpenAPI description)
    for path, methods in app.openapi()["paths"].items():
        if path in DEMO_ALLOWED_CHANGES:
            continue
        for method in set(methods) - {"get", "head", "options"}:
            url = path.replace("{", "").replace("}", "")  # any value fills a slot
            response = client.request(method, url, json={}, headers=CSRF)
            assert response.json() == {"detail": DEMO_REFUSAL}, (method, path)
            checked += 1
    assert checked >= 10
