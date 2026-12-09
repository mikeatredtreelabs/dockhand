"""The web API: sign-in, sessions, roles and tenant walls over HTTP (decision 0019)."""

import pytest
from conftest import (
    TEST_APPROVER_DATABASE_URL,
    TEST_AUTH_DATABASE_URL,
    TEST_PASSWORD,
    TEST_WEB_DATABASE_URL,
)
from fastapi.testclient import TestClient

from dockhand.api.main import app
from dockhand.api.settings import Settings, get_settings
from dockhand.warehouse import catalog

CSRF = {"X-Requested-With": "dockhand"}


def _settings(secure: bool) -> Settings:
    return Settings(
        TEST_AUTH_DATABASE_URL,
        TEST_WEB_DATABASE_URL,
        TEST_APPROVER_DATABASE_URL,
        secure_cookies=secure,
    )


@pytest.fixture
def client(accounts):
    # The test client talks plain http, so the cookie must not be Secure for it to come back
    app.dependency_overrides[get_settings] = lambda: _settings(secure=False)
    yield TestClient(app)
    app.dependency_overrides.clear()


def _sign_in(client: TestClient, email: str, password: str = TEST_PASSWORD):
    return client.post(
        "/api/auth/sign-in", json={"email": email, "password": password}, headers=CSRF
    )


def test_sign_in_sets_a_locked_down_cookie(accounts):
    app.dependency_overrides[get_settings] = lambda: _settings(secure=True)
    try:
        response = _sign_in(TestClient(app), "admin@redclay.example")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
    assert response.json()["role"] == "admin"


def test_me_needs_a_session(client):
    assert client.get("/api/me").status_code == 401

    _sign_in(client, "viewer@redclay.example")
    me = client.get("/api/me").json()

    assert me["role"] == "viewer" and "view_console" in me["permissions"]
    assert "decide_approvals" not in me["permissions"]


def test_requests_that_change_something_need_the_csrf_header(client):
    response = client.post(
        "/api/auth/sign-in",
        json={"email": "admin@redclay.example", "password": TEST_PASSWORD},
    )

    assert response.status_code == 403


def test_wrong_password_then_lockout(client):
    for _ in range(5):
        assert _sign_in(client, "admin@redclay.example", "not the password").status_code == 401
    assert _sign_in(client, "admin@redclay.example").status_code == 429


def test_sign_out_ends_the_session(client):
    _sign_in(client, "admin@redclay.example")
    assert client.post("/api/auth/sign-out", headers=CSRF).status_code == 204
    assert client.get("/api/me").status_code == 401


def test_a_made_up_session_cookie_is_refused(client):
    client.cookies.set("dockhand_session", "x" * 43)
    assert client.get("/api/me").status_code == 401


@pytest.mark.parametrize(
    ("email", "brands"),
    [
        ("admin@redclay.example", {b.id for b in catalog.BRANDS}),
        ("viewer@redclay.example", {b.id for b in catalog.BRANDS}),
        ("kettle@brands.example", {"kettle-ridge"}),
        ("admin@harborpoint.example", {b.id for b in catalog.OTHER_BRANDS}),
    ],
)
def test_each_user_sees_only_their_tenants_data(client, email, brands):
    _sign_in(client, email)

    assert {b["id"] for b in client.get("/api/brands").json()} == brands
    assert {s["brand_id"] for s in client.get("/api/inventory").json()} == brands


def test_exceptions_are_scoped_too(client, accounts):
    from dockhand.warehouse.simulator import WarehouseSimulator

    WarehouseSimulator(accounts, seed=3).run(48)
    accounts.commit()
    _sign_in(client, "kettle@brands.example")

    rows = client.get("/api/exceptions").json()

    assert rows and {r["brand_id"] for r in rows} == {"kettle-ridge"}


def test_responses_carry_security_headers(client):
    headers = client.get("/health").headers

    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert headers["cache-control"] == "no-store"
