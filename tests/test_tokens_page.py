"""The Tokens pages (decision 0031): access tokens for the MCP server, made and revoked in
the browser.

A person makes a token after typing their password again, sees it once, and can revoke it.
A 3PL's admins see and revoke their 3PL's tokens and read its MCP call log. The database's
rules are tested directly too, so the walls hold even if the API's own checks were wrong.
"""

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

from dockhand.accounts.tokens import MAX_ACTIVE_TOKENS, TOKEN_PREFIX, create_token, token_user
from dockhand.api.main import app
from dockhand.api.settings import Settings, get_settings
from dockhand.warehouse import catalog

CSRF = {"X-Requested-With": "dockhand"}
WRONG_PASSWORD = "not my password"  # noqa: S105 - an invented wrong password for tests


def _settings(demo_mode: bool = False) -> Settings:
    return Settings(
        TEST_AUTH_DATABASE_URL,
        TEST_WEB_DATABASE_URL,
        TEST_APPROVER_DATABASE_URL,
        secure_cookies=False,
        admin_database_url=TEST_TENANT_ADMIN_DATABASE_URL,
        demo_mode=demo_mode,
    )


@pytest.fixture
def api(accounts):
    app.dependency_overrides[get_settings] = _settings
    yield accounts
    app.dependency_overrides.clear()


@pytest.fixture
def auth_conn(accounts):
    with psycopg.connect(TEST_AUTH_DATABASE_URL, autocommit=True) as conn:
        yield conn


def _sign_in(email: str) -> TestClient:
    client = TestClient(app)
    response = client.post(
        "/api/auth/sign-in", json={"email": email, "password": TEST_PASSWORD}, headers=CSRF
    )
    assert response.status_code == 200, response.text
    return client


def _make(client: TestClient, password: str = TEST_PASSWORD, **fields):
    body = {"label": "my laptop", "days": 30, "password": password} | fields
    return client.post("/api/tokens", json=body, headers=CSRF)


def _revoke(client: TestClient, number: str, admin: bool = False) -> int:
    path = f"/api/admin/tokens/{number}/revoke" if admin else f"/api/tokens/{number}/revoke"
    return client.post(path, headers=CSRF).status_code


# --- Your own tokens --------------------------------------------------------------------


def test_a_person_makes_a_token_and_sees_it_only_once(api, auth_conn):
    victor = _sign_in("viewer@redclay.example")

    made = _make(victor)

    assert made.status_code == 201
    secret = made.json()["secret"]
    assert secret.startswith(TOKEN_PREFIX)
    number = made.json()["token"]["token_number"]
    # It works for the MCP server, as Victor
    user, found = token_user(auth_conn, secret)
    assert (user.email, found) == ("viewer@redclay.example", number)
    # The list never carries the token again, nor its fingerprint
    listed = victor.get("/api/tokens").json()
    assert [t["token_number"] for t in listed["tokens"]] == [number]
    assert secret not in str(listed)
    assert "token_hash" not in str(listed)
    assert listed["max_days"] == 90
    assert listed["mcp_url"].endswith("/mcp")


def test_making_a_token_asks_for_the_password_and_counts_wrong_ones(api):
    victor = _sign_in("viewer@redclay.example")

    for _ in range(5):
        assert _make(victor, password=WRONG_PASSWORD).status_code == 400

    # Locked like sign-in: even the right password waits 15 minutes
    assert _make(victor).status_code == 429
    assert victor.get("/api/tokens").json()["tokens"] == []


@pytest.mark.parametrize(
    "fields", [{"label": ""}, {"label": "x" * 101}, {"days": 0}, {"days": 91}, {"label": "  "}]
)
def test_a_token_needs_a_label_and_a_lifetime_of_at_most_90_days(api, fields):
    victor = _sign_in("viewer@redclay.example")

    assert _make(victor, **fields).status_code == 422


def test_a_person_can_have_only_so_many_tokens_working(api):
    victor = _sign_in("viewer@redclay.example")
    for i in range(MAX_ACTIVE_TOKENS):
        assert _make(victor, label=f"device {i}").status_code == 201

    assert _make(victor, label="one too many").status_code == 422

    # Revoking one makes room again
    first = victor.get("/api/tokens").json()["tokens"][-1]["token_number"]
    assert _revoke(victor, first) == 200
    assert _make(victor, label="replacement").status_code == 201


def test_a_person_revokes_their_own_token_for_good(api, auth_conn):
    victor = _sign_in("viewer@redclay.example")
    made = _make(victor).json()
    number = made["token"]["token_number"]

    assert _revoke(victor, number) == 200

    assert token_user(auth_conn, made["secret"]) is None
    token = victor.get("/api/tokens").json()["tokens"][0]
    assert token["revoked_at"] is not None
    assert _revoke(victor, number) == 404  # already revoked


def test_a_person_sees_and_revokes_only_their_own_tokens(api, auth_conn):
    sam = _sign_in("supervisor@redclay.example")
    victor = _sign_in("viewer@redclay.example")
    sams = _make(sam).json()

    assert victor.get("/api/tokens").json()["tokens"] == []
    assert _revoke(victor, sams["token"]["token_number"]) == 404
    assert token_user(auth_conn, sams["secret"]) is not None


def test_a_brand_user_can_have_a_token_too(api):
    kettle = _sign_in("kettle@brands.example")

    assert _make(kettle).status_code == 201


def test_token_numbers_in_the_address_must_look_like_one(api):
    victor = _sign_in("viewer@redclay.example")

    assert _revoke(victor, "TOK-1 OR 1=1") == 422


def test_the_live_demo_has_no_tokens_pages(accounts):
    # The MCP server is off in the live demo, so its tokens are too
    app.dependency_overrides[get_settings] = lambda: _settings(demo_mode=True)
    try:
        client = TestClient(app)
        assert client.get("/api/tokens").status_code == 404
        assert client.get("/api/admin/tokens").status_code == 404
        assert client.post("/api/tokens", json={}, headers=CSRF).status_code == 403
    finally:
        app.dependency_overrides.clear()


# --- Admins: the 3PL's tokens and call log -----------------------------------------------


def test_an_admin_sees_every_token_of_their_3pl_and_no_other(api):
    create_token(api, "viewer@redclay.example", "victor's laptop")
    create_token(api, "kettle@brands.example", "kettle's script")
    create_token(api, "tide@brands.example", "another 3pl")
    rosa = _sign_in("admin@redclay.example")

    found = rosa.get("/api/admin/tokens").json()

    assert sorted(t["label"] for t in found) == ["kettle's script", "victor's laptop"]


def test_an_admin_revokes_someone_elses_token_and_it_is_logged(api, auth_conn):
    number, secret = create_token(api, "viewer@redclay.example", "victor's laptop")
    rosa = _sign_in("admin@redclay.example")

    assert _revoke(rosa, number, admin=True) == 200

    assert token_user(auth_conn, secret) is None
    change = rosa.get("/api/admin/changes").json()[0]
    assert (change["field"], change["old_value"], change["new_value"]) == (
        "token",
        "working",
        "revoked",
    )
    assert number in change["subject"]
    revoked_by = api.execute(
        "SELECT revoked_by FROM accounts.access_tokens WHERE token_number = %s", (number,)
    ).fetchone()[0]
    assert revoked_by.startswith("USR-")


def test_an_admin_cannot_revoke_another_3pls_token(api, auth_conn):
    number, secret = create_token(api, "viewer@redclay.example", "victor's laptop")
    hana = _sign_in("admin@harborpoint.example")

    assert _revoke(hana, number, admin=True) == 404
    assert token_user(auth_conn, secret) is not None


def test_only_admins_reach_the_3pls_tokens_and_call_log(api):
    number, _ = create_token(api, "viewer@redclay.example", "victor's laptop")
    sam = _sign_in("supervisor@redclay.example")

    assert sam.get("/api/admin/tokens").status_code == 403
    assert sam.get("/api/admin/mcp-calls").status_code == 403
    assert _revoke(sam, number, admin=True) == 403


def test_an_admin_reads_their_3pls_mcp_call_log(api):
    for threepl in (catalog.THREEPL_ID, catalog.OTHER_THREEPL_ID):
        api.execute(
            "INSERT INTO accounts.mcp_calls (user_number, token_number, threepl_id, tool, "
            "inputs, outcome) VALUES ('USR-000002', 'TOK-000001', %s, 'get_order', "
            "'{\"order_number\": \"ORD-000001\"}', 'ok')",
            (threepl,),
        )
    api.commit()
    rosa = _sign_in("admin@redclay.example")

    calls = rosa.get("/api/admin/mcp-calls").json()

    assert len(calls) == 1
    assert calls[0]["tool"] == "get_order"
    assert calls[0]["inputs"] == {"order_number": "ORD-000001"}


# --- The database's own rules -----------------------------------------------------------


def _admin_desk(threepl: str) -> psycopg.Connection:
    conn = psycopg.connect(TEST_TENANT_ADMIN_DATABASE_URL)
    conn.execute("SELECT set_config('dockhand.threepl_id', %s, true)", (threepl,))
    return conn


def test_the_admin_desk_sees_and_revokes_only_its_own_3pls_tokens(api):
    number, _ = create_token(api, "viewer@redclay.example", "victor's laptop")

    with _admin_desk(catalog.OTHER_THREEPL_ID) as conn:
        assert conn.execute("SELECT token_number FROM accounts.access_tokens").fetchall() == []
        revoked = conn.execute(
            "UPDATE accounts.access_tokens SET revoked_at = now() RETURNING token_number"
        ).fetchall()
        assert revoked == []
        assert conn.execute("SELECT tool FROM accounts.mcp_calls").fetchall() == []


def test_the_admin_desk_can_never_read_a_tokens_fingerprint(api):
    create_token(api, "viewer@redclay.example", "victor's laptop")

    denied = pytest.raises(psycopg.errors.InsufficientPrivilege)
    with _admin_desk(catalog.THREEPL_ID) as conn, denied:
        conn.execute("SELECT token_hash FROM accounts.access_tokens")


def test_a_revoked_token_can_never_be_brought_back(api):
    number, _ = create_token(api, "viewer@redclay.example", "victor's laptop")
    api.execute(
        "UPDATE accounts.access_tokens SET revoked_at = now() WHERE token_number = %s", (number,)
    )
    api.commit()

    # Not even the development user, who owns the table
    with pytest.raises(psycopg.errors.RaiseException):
        api.execute(
            "UPDATE accounts.access_tokens SET revoked_at = NULL WHERE token_number = %s",
            (number,),
        )
    api.rollback()


def test_the_database_refuses_a_token_longer_than_90_days(api):
    with pytest.raises(psycopg.errors.CheckViolation):
        api.execute(
            "INSERT INTO accounts.access_tokens (token_hash, user_number, label, "
            "password_version, expires_at) SELECT 'x', user_number, 'long', password_version, "
            "now() + interval '91 days' FROM accounts.users LIMIT 1"
        )
    api.rollback()


def test_the_login_desk_cannot_move_a_token_to_someone_else(api, auth_conn):
    number, _ = create_token(api, "viewer@redclay.example", "victor's laptop")

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        auth_conn.execute(
            "UPDATE accounts.access_tokens SET user_number = 'USR-000001' WHERE token_number = %s",
            (number,),
        )
