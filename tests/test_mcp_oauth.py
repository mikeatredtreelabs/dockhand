"""OAuth for the MCP server: Dockhand as its own authorization server (decision 0031).

The tests play the assistant (Claude, say) and the person's browser through the whole
standard flow: find out how to sign in, register, send the person to /authorize, the
person signs in and clicks Allow on the website's /connect page, swap the code (with its
PKCE secret) for keys, then call /mcp. Then the ways a connection must stop working.
"""

import base64
import hashlib
import secrets
from urllib.parse import parse_qs, urlsplit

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

from dockhand.accounts import oauth
from dockhand.accounts.tokens import create_token
from dockhand.api.main import app
from dockhand.api.settings import Settings, get_settings
from dockhand.warehouse import catalog

# OAuth requires https except on this computer, so the tests use "localhost"
BASE = "http://localhost"
MCP_URL = f"{BASE}/mcp"
WEB_URL = "http://localhost:3000"
REDIRECT = "http://localhost:33418/callback"  # where an app like Claude Code listens
CSRF = {"X-Requested-With": "dockhand"}
PROTOCOL = "2025-06-18"


def _settings(demo_mode: bool = False) -> Settings:
    return Settings(
        TEST_AUTH_DATABASE_URL,
        TEST_WEB_DATABASE_URL,
        TEST_APPROVER_DATABASE_URL,
        secure_cookies=False,
        admin_database_url=TEST_TENANT_ADMIN_DATABASE_URL,
        demo_mode=demo_mode,
        mcp_allowed_hosts=("localhost",),
        mcp_url=MCP_URL,
        web_url=WEB_URL,
    )


@pytest.fixture
def client(accounts):
    app.dependency_overrides[get_settings] = _settings
    with TestClient(app, base_url=BASE) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def demo_client(accounts):
    app.dependency_overrides[get_settings] = lambda: _settings(demo_mode=True)
    with TestClient(app, base_url=BASE) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _pkce() -> tuple[str, str]:
    """A PKCE secret (verifier) and the challenge sent with /authorize."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _register(client: TestClient, name: str = "Claude Code", redirect: str = REDIRECT):
    return client.post(
        "/register",
        json={
            "client_name": name,
            "redirect_uris": [redirect],
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        },
    )


def _authorize(client: TestClient, client_id: str, challenge: str, **extra):
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "abc123",
        "resource": MCP_URL,
    } | extra
    return client.get("/authorize", params=params, follow_redirects=False)


def _query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def _sign_in(client: TestClient, email: str) -> None:
    response = client.post(
        "/api/auth/sign-in", json={"email": email, "password": TEST_PASSWORD}, headers=CSRF
    )
    assert response.status_code == 200, response.text


def _request(client: TestClient) -> tuple[str, str, str]:
    """Register an app and start a request. Returns (client id, PKCE verifier, request key)."""
    client_id = _register(client).json()["client_id"]
    verifier, challenge = _pkce()
    response = _authorize(client, client_id, challenge)
    assert response.status_code == 302, response.text
    return client_id, verifier, _query(response.headers["location"])["request"]


def _allow(client: TestClient, key: str, allow: bool = True) -> dict[str, str]:
    response = client.post(
        f"/api/oauth/requests/{key}/decision", json={"allow": allow}, headers=CSRF
    )
    assert response.status_code == 200, response.text
    return _query(response.json()["redirect_to"])


def _decision(client: TestClient, key: str, allow: bool = True):
    return client.post(f"/api/oauth/requests/{key}/decision", json={"allow": allow}, headers=CSRF)


def _swap_code(client: TestClient, client_id: str, verifier: str, code: str):
    return client.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "client_id": client_id,
            "code_verifier": verifier,
            "resource": MCP_URL,
        },
    )


def _refresh(client: TestClient, client_id: str, refresh_token: str):
    return client.post(
        "/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": client_id,
        },
    )


def _connect(client: TestClient, email: str = "viewer@redclay.example") -> tuple[str, dict]:
    """The whole flow for one person. Returns (client id, the token answer)."""
    client_id, verifier, key = _request(client)
    _sign_in(client, email)
    code = _allow(client, key)["code"]
    response = _swap_code(client, client_id, verifier, code)
    assert response.status_code == 200, response.text
    return client_id, response.json()


def _mcp(client: TestClient, token: str | None, method: str = "tools/list", params=None):
    headers = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTOCOL}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return client.post("/mcp", json=body, headers=headers)


# --- Finding out how to sign in --------------------------------------------------------


def test_an_assistant_finds_how_to_sign_in_from_a_401(client):
    response = _mcp(client, None)

    assert response.status_code == 401
    header = response.headers["www-authenticate"]
    metadata_url = header.split('resource_metadata="')[1].rstrip('"')
    resource = client.get(urlsplit(metadata_url).path).json()
    assert resource["resource"] == MCP_URL
    assert resource["authorization_servers"] == [BASE]
    server = client.get("/.well-known/oauth-authorization-server").json()
    assert server["registration_endpoint"] == f"{BASE}/register"
    assert server["code_challenge_methods_supported"] == ["S256"]


# --- The whole flow ---------------------------------------------------------------------


def test_a_person_connects_an_assistant_and_it_reads_as_them(client, accounts):
    client_id, verifier, key = _request(client)

    # The Allow page shows the app and where it will send the person back
    info = client.get(f"/api/oauth/requests/{key}").json()
    assert (info["client_name"], info["redirect_host"], info["you"]) == (
        "Claude Code",
        "localhost:33418",
        None,
    )
    _sign_in(client, "kettle@brands.example")
    assert client.get(f"/api/oauth/requests/{key}").json()["you"]["role"] == "brand_user"

    back = _allow(client, key)
    assert back["state"] == "abc123" and back["code"]
    keys = _swap_code(client, client_id, verifier, back["code"]).json()
    assert keys["access_token"].startswith(oauth.ACCESS_PREFIX)
    assert keys["refresh_token"].startswith(oauth.REFRESH_PREFIX)
    assert keys["expires_in"] == 3600 and keys["scope"] == oauth.SCOPE

    assert _mcp(client, keys["access_token"]).status_code == 200
    # A tool call is logged under the connection's number, as the brand user
    _mcp(client, keys["access_token"], "tools/call", {"name": "get_stock", "arguments": {}})
    logged = accounts.execute("SELECT token_number, user_number FROM accounts.mcp_calls").fetchone()
    assert logged[0].startswith("CON-")
    # Nothing secret is stored: no code, key or request key in the tables
    stored = accounts.execute(
        "SELECT string_agg(token_hash, ',') FROM accounts.oauth_tokens"
    ).fetchone()[0]
    for secret in (back["code"], keys["access_token"], keys["refresh_token"], key):
        assert secret not in stored


def test_saying_no_sends_the_person_back_without_a_code(client):
    _, _, key = _request(client)
    _sign_in(client, "viewer@redclay.example")

    back = _allow(client, key, allow=False)

    assert back["error"] == "access_denied" and back["state"] == "abc123"
    assert "code" not in back
    # Decided is decided: the request cannot be allowed afterwards
    response = client.post(
        f"/api/oauth/requests/{key}/decision", json={"allow": True}, headers=CSRF
    )
    assert response.status_code == 404


def test_allowing_needs_a_signed_in_person_who_has_chosen_a_password(client, accounts):
    _, _, key = _request(client)

    response = client.post(
        f"/api/oauth/requests/{key}/decision", json={"allow": True}, headers=CSRF
    )
    assert response.status_code == 401

    _sign_in(client, "viewer@redclay.example")
    accounts.execute(
        "UPDATE accounts.users SET must_change_password = true "
        "WHERE email = 'viewer@redclay.example'"
    )
    accounts.commit()
    response = client.post(
        f"/api/oauth/requests/{key}/decision", json={"allow": True}, headers=CSRF
    )
    assert response.status_code == 403


def test_a_request_waits_only_10_minutes(client, accounts):
    _, _, key = _request(client)
    accounts.execute("UPDATE accounts.oauth_grants SET requested_at = now() - interval '11 min'")
    accounts.commit()
    _sign_in(client, "viewer@redclay.example")

    assert client.get(f"/api/oauth/requests/{key}").status_code == 404
    response = client.post(
        f"/api/oauth/requests/{key}/decision", json={"allow": True}, headers=CSRF
    )
    assert response.status_code == 404


# --- What /authorize and /register refuse ------------------------------------------------


def test_keys_are_only_for_dockhands_mcp_server(client):
    client_id = _register(client).json()["client_id"]
    _, challenge = _pkce()

    response = _authorize(client, client_id, challenge, resource="https://elsewhere.example/mcp")

    assert response.status_code == 302
    assert _query(response.headers["location"])["error"] == "invalid_target"


def test_an_unregistered_redirect_address_is_refused(client):
    client_id = _register(client).json()["client_id"]
    _, challenge = _pkce()

    response = _authorize(client, client_id, challenge, redirect_uri="https://evil.example/cb")

    assert response.status_code == 400  # not sent anywhere: the address is not trusted


@pytest.mark.parametrize(
    "redirect",
    ["http://evil.example/cb", "https://user:pw@evil.example/cb", "ftp://localhost/cb"],
)
def test_an_app_may_only_send_people_back_to_https_or_this_computer(client, redirect):
    response = _register(client, redirect=redirect)

    assert response.status_code == 400
    assert response.json()["error"] == "invalid_redirect_uri"


def test_registrations_are_capped_per_hour(client, monkeypatch):
    monkeypatch.setattr(oauth, "MAX_REGISTRATIONS_PER_HOUR", 2)

    codes = [_register(client).status_code for _ in range(3)]

    assert codes == [201, 201, 400]


# --- The code and the keys ----------------------------------------------------------------


def test_the_code_needs_the_pkce_secret_of_the_app_that_asked(client):
    client_id, _, key = _request(client)
    _sign_in(client, "viewer@redclay.example")
    code = _allow(client, key)["code"]

    response = _swap_code(client, client_id, "not-the-secret-" + "x" * 40, code)

    assert response.status_code == 400 and response.json()["error"] == "invalid_grant"


def test_a_code_used_twice_revokes_the_connection(client):
    client_id, verifier, key = _request(client)
    _sign_in(client, "viewer@redclay.example")
    code = _allow(client, key)["code"]
    keys = _swap_code(client, client_id, verifier, code).json()

    again = _swap_code(client, client_id, verifier, code)

    assert again.status_code == 400
    assert _mcp(client, keys["access_token"]).status_code == 401


def test_a_refresh_token_works_once_and_a_reused_one_revokes_the_connection(client):
    client_id, first = _connect(client)

    second = _refresh(client, client_id, first["refresh_token"])
    assert second.status_code == 200
    second = second.json()
    assert second["refresh_token"] != first["refresh_token"]
    assert _mcp(client, second["access_token"]).status_code == 200

    # Someone replays the old refresh token: refused, and the connection stops for everyone
    assert _refresh(client, client_id, first["refresh_token"]).status_code == 400
    assert _mcp(client, second["access_token"]).status_code == 401
    assert _refresh(client, client_id, second["refresh_token"]).status_code == 400


def test_an_expired_access_token_is_refused(client, accounts):
    _, keys = _connect(client)
    accounts.execute(
        "UPDATE accounts.oauth_tokens SET created_at = now() - interval '2 hours', "
        "expires_at = now() - interval '1 hour' WHERE kind = 'access'"
    )
    accounts.commit()

    assert _mcp(client, keys["access_token"]).status_code == 401


def test_a_key_issued_for_another_address_is_refused(client, accounts):
    _, keys = _connect(client)
    accounts.execute("UPDATE accounts.oauth_grants SET resource = 'https://elsewhere.example/mcp'")
    accounts.commit()

    assert _mcp(client, keys["access_token"]).status_code == 401


@pytest.mark.parametrize("what", ["password changed", "login turned off"])
def test_a_connection_stops_when_its_person_changes(client, accounts, what):
    client_id, keys = _connect(client)
    change = (
        "password_version = password_version + 1"
        if what == "password changed"
        else "disabled_at = now()"
    )
    accounts.execute(
        f"UPDATE accounts.users SET {change} WHERE email = 'viewer@redclay.example'"  # noqa: S608 - one of two fixed strings above
    )
    accounts.commit()

    assert _mcp(client, keys["access_token"]).status_code == 401
    assert _refresh(client, client_id, keys["refresh_token"]).status_code == 400


def test_an_app_can_disconnect_itself(client):
    client_id, keys = _connect(client)

    # The library's form wants a client_secret field even for an app without a secret
    response = client.post(
        "/revoke",
        data={"token": keys["access_token"], "client_id": client_id, "client_secret": ""},
    )

    assert response.status_code == 200
    assert _mcp(client, keys["access_token"]).status_code == 401
    assert _refresh(client, client_id, keys["refresh_token"]).status_code == 400


def test_the_call_limits_count_per_connection_across_access_tokens(client, monkeypatch):
    from datetime import timedelta

    from dockhand.accounts import tokens

    monkeypatch.setattr(tokens, "CALL_LIMITS", ((timedelta(minutes=1), 2),))
    client_id, first = _connect(client, "kettle@brands.example")
    second = _refresh(client, client_id, first["refresh_token"]).json()
    call = {"name": "get_stock", "arguments": {}}

    first_call = _mcp(client, first["access_token"], "tools/call", call).json()["result"]
    second_call = _mcp(client, second["access_token"], "tools/call", call).json()["result"]
    third_call = _mcp(client, second["access_token"], "tools/call", call).json()["result"]

    # Two calls on two different access tokens used up the connection's limit
    assert not first_call["isError"] and not second_call["isError"]
    assert third_call["isError"] and "try again" in str(third_call["content"]).lower()


# --- Connections on the Tokens page ---------------------------------------------------------


def test_a_person_sees_and_revokes_their_connections(client):
    client_id, keys = _connect(client)

    page = client.get("/api/tokens").json()
    assert [c["client_name"] for c in page["connections"]] == ["Claude Code"]
    number = page["connections"][0]["grant_number"]

    response = client.post(f"/api/connections/{number}/revoke", headers=CSRF)

    assert response.status_code == 200 and response.json()["revoked_at"]
    assert _mcp(client, keys["access_token"]).status_code == 401


def test_an_admin_sees_and_revokes_their_3pls_connections_and_it_is_logged(client, accounts):
    _, keys = _connect(client, "kettle@brands.example")
    admin = TestClient(app, base_url=BASE)
    _sign_in(admin, "admin@redclay.example")
    other = TestClient(app, base_url=BASE)
    _sign_in(other, "admin@harborpoint.example")

    assert other.get("/api/admin/connections").json() == []
    found = admin.get("/api/admin/connections").json()
    assert [c["name"] for c in found] == ["Kettle team"]
    number = found[0]["grant_number"]
    assert other.post(f"/api/admin/connections/{number}/revoke", headers=CSRF).status_code == 404

    assert admin.post(f"/api/admin/connections/{number}/revoke", headers=CSRF).status_code == 200

    assert _mcp(client, keys["access_token"]).status_code == 401
    change = admin.get("/api/admin/changes").json()[0]
    assert change["field"] == "connection" and number in change["subject"]


# --- The live demo ----------------------------------------------------------------------------


def test_the_demo_connects_an_assistant_as_one_of_its_roles(demo_client, accounts):
    client_id, verifier, key = _request(demo_client)

    info = demo_client.get(f"/api/oauth/requests/{key}").json()
    assert info["demo_mode"] and info["you"] is None
    response = demo_client.post(
        "/api/oauth/demo-allow", json={"request": key, "role": "supervisor"}, headers=CSRF
    )
    assert response.status_code == 200, response.text
    code = _query(response.json()["redirect_to"])["code"]
    keys = _swap_code(demo_client, client_id, verifier, code).json()

    assert _mcp(demo_client, keys["access_token"]).status_code == 200


def test_the_demo_refuses_personal_access_tokens_at_mcp(demo_client, accounts):
    _, token = create_token(accounts, "viewer@redclay.example", "test")

    assert _mcp(demo_client, token).status_code == 401


def test_allowing_as_a_demo_role_works_only_in_the_demo(client):
    _, _, key = _request(client)

    response = client.post(
        "/api/oauth/demo-allow", json={"request": key, "role": "admin"}, headers=CSRF
    )

    assert response.status_code == 404


# --- The database's own rules -------------------------------------------------------------


def test_a_decision_can_never_be_changed(client, accounts):
    _, _, key = _request(client)
    _sign_in(client, "viewer@redclay.example")
    _allow(client, key, allow=False)

    with pytest.raises(psycopg.errors.RaiseException):
        accounts.execute("UPDATE accounts.oauth_grants SET decision = 'allowed'")
    accounts.rollback()


def test_the_admin_desk_never_reads_keys_or_request_keys(client, accounts):
    _connect(client)
    with psycopg.connect(TEST_TENANT_ADMIN_DATABASE_URL) as conn:
        conn.execute("SELECT set_config('dockhand.threepl_id', %s, true)", (catalog.THREEPL_ID,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT request_hash FROM accounts.oauth_grants")
    with (
        psycopg.connect(TEST_TENANT_ADMIN_DATABASE_URL) as conn,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        conn.execute("SELECT token_hash FROM accounts.oauth_tokens")


def test_the_login_desk_cannot_move_a_connection_to_someone_else(client):
    _connect(client)
    with (
        psycopg.connect(TEST_AUTH_DATABASE_URL, autocommit=True) as conn,
        pytest.raises(psycopg.errors.RaiseException),
    ):
        conn.execute("UPDATE accounts.oauth_grants SET user_number = 'USR-000001'")
