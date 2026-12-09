"""Tenant admin, users (Phase 5 step 4a, decision 0023).

A 3PL's admin adds users with a temporary password, changes roles, turns logins off and
on, and issues new temporary passwords; every change is logged. A temporary password must
be replaced before anything else works. The database's policies are tested directly too,
so the walls hold even if the API's own checks were wrong.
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

from dockhand.accounts.passwords import hash_password
from dockhand.accounts.store import User
from dockhand.api.main import app
from dockhand.api.settings import Settings, get_settings
from dockhand.warehouse import catalog

CSRF = {"X-Requested-With": "dockhand"}
NEW_PASSWORD = "a-brand-new-passphrase"  # noqa: S105 - an invented password for tests only


@pytest.fixture
def admin_api(accounts):
    app.dependency_overrides[get_settings] = lambda: Settings(
        TEST_AUTH_DATABASE_URL,
        TEST_WEB_DATABASE_URL,
        TEST_APPROVER_DATABASE_URL,
        secure_cookies=False,
        admin_database_url=TEST_TENANT_ADMIN_DATABASE_URL,
    )
    yield accounts
    app.dependency_overrides.clear()


def _sign_in(email: str, password: str = TEST_PASSWORD) -> TestClient:
    client = TestClient(app)
    response = client.post(
        "/api/auth/sign-in", json={"email": email, "password": password}, headers=CSRF
    )
    assert response.status_code == 200, response.text
    return client


def _number(conn, email: str) -> str:
    return conn.execute(
        "SELECT user_number FROM accounts.users WHERE email = %s", (email,)
    ).fetchone()[0]


def _change(client: TestClient, number: str, **fields) -> int:
    return client.patch(f"/api/admin/users/{number}", json=fields, headers=CSRF).status_code


def _temporary(client: TestClient, number: str) -> int:
    return client.post(f"/api/admin/users/{number}/temporary-password", headers=CSRF).status_code


def _add(client: TestClient, **fields):
    body = {"email": "new@redclay.example", "name": "Nia", "role": "viewer"} | fields
    return client.post("/api/admin/users", json=body, headers=CSRF)


# --- Adding a user and their first sign-in ---------------------------------------------


def test_an_admin_adds_a_user_who_must_choose_a_password_first(admin_api):
    rosa = _sign_in("admin@redclay.example")

    added = _add(rosa)

    assert added.status_code == 201
    temporary = added.json()["temporary_password"]
    assert len(temporary) >= 12
    assert added.json()["user"]["must_change_password"] is True
    # The temporary password is never stored as text
    stored = admin_api.execute(
        "SELECT password_hash FROM accounts.users WHERE email = 'new@redclay.example'"
    ).fetchone()[0]
    assert temporary not in stored

    nia = _sign_in("new@redclay.example", temporary)
    assert nia.get("/api/me").json()["must_change_password"] is True
    blocked = nia.get("/api/exceptions")
    assert (blocked.status_code, blocked.json()["detail"]) == (403, "Choose a new password first.")

    changed = nia.post(
        "/api/auth/change-password",
        json={"current_password": temporary, "new_password": NEW_PASSWORD},
        headers=CSRF,
    )

    assert changed.status_code == 200
    assert changed.json()["must_change_password"] is False
    assert nia.get("/api/exceptions").status_code == 200  # the new session cookie works
    _sign_in("new@redclay.example", NEW_PASSWORD)


def test_changing_a_password_ends_every_older_session(admin_api):
    phone = _sign_in("viewer@redclay.example")
    laptop = _sign_in("viewer@redclay.example")

    changed = laptop.post(
        "/api/auth/change-password",
        json={"current_password": TEST_PASSWORD, "new_password": NEW_PASSWORD},
        headers=CSRF,
    )

    assert changed.status_code == 200
    assert laptop.get("/api/me").status_code == 200
    assert phone.get("/api/me").status_code == 401


def test_a_password_change_needs_the_current_password_and_a_strong_new_one(admin_api):
    victor = _sign_in("viewer@redclay.example")

    def change(current: str, new: str) -> int:
        return victor.post(
            "/api/auth/change-password",
            json={"current_password": current, "new_password": new},
            headers=CSRF,
        ).status_code

    assert change("not-my-password-at-all", NEW_PASSWORD) == 400
    assert change(TEST_PASSWORD, "short") == 422
    assert change(TEST_PASSWORD, TEST_PASSWORD) == 422  # the same password again
    assert victor.get("/api/me").status_code == 200  # nothing changed


def test_a_brand_user_needs_one_of_the_3pls_own_brands(admin_api):
    rosa = _sign_in("admin@redclay.example")

    assert _add(rosa, role="brand_user").status_code == 422
    assert _add(rosa, role="viewer", brand_id="kettle-ridge").status_code == 422
    assert _add(rosa, role="brand_user", brand_id="tidewater").status_code == 422  # Harbor's
    assert _add(rosa, role="owner").status_code == 422
    added = _add(rosa, role="brand_user", brand_id="kettle-ridge")
    assert added.status_code == 201
    assert added.json()["user"]["brand_id"] == "kettle-ridge"


def test_an_email_that_already_has_a_login_is_refused(admin_api):
    rosa = _sign_in("admin@redclay.example")

    assert _add(rosa, email="Viewer@RedClay.example").status_code == 409


# --- Changing users ---------------------------------------------------------------------


def test_an_admin_changes_a_role_and_it_applies_at_once(admin_api):
    rosa = _sign_in("admin@redclay.example")
    victor = _sign_in("viewer@redclay.example")
    number = _number(admin_api, "viewer@redclay.example")
    assert "request_briefing" not in victor.get("/api/me").json()["permissions"]

    changed = rosa.patch(f"/api/admin/users/{number}", json={"role": "supervisor"}, headers=CSRF)

    assert changed.status_code == 200
    assert changed.json()["role"] == "supervisor"
    me = victor.get("/api/me").json()  # the same session, read again
    assert (me["role"], "request_briefing" in me["permissions"]) == ("supervisor", True)


def test_turning_a_login_off_ends_its_sessions_and_on_lets_it_sign_in_again(admin_api):
    rosa = _sign_in("admin@redclay.example")
    sam = _sign_in("supervisor@redclay.example")
    number = _number(admin_api, "supervisor@redclay.example")

    off = rosa.patch(f"/api/admin/users/{number}", json={"disabled": True}, headers=CSRF)

    assert off.json()["disabled"] is True
    assert sam.get("/api/me").status_code == 401

    rosa.patch(f"/api/admin/users/{number}", json={"disabled": False}, headers=CSRF)
    _sign_in("supervisor@redclay.example")


def test_a_temporary_password_ends_the_users_sessions(admin_api):
    rosa = _sign_in("admin@redclay.example")
    sam = _sign_in("supervisor@redclay.example")
    number = _number(admin_api, "supervisor@redclay.example")

    issued = rosa.post(f"/api/admin/users/{number}/temporary-password", headers=CSRF)

    assert issued.status_code == 200
    assert issued.json()["user"]["must_change_password"] is True
    assert sam.get("/api/me").status_code == 401
    again = _sign_in("supervisor@redclay.example", issued.json()["temporary_password"])
    assert again.get("/api/me").json()["must_change_password"] is True


def test_an_admin_cannot_change_their_own_login(admin_api):
    rosa = _sign_in("admin@redclay.example")
    me = _number(admin_api, "admin@redclay.example")

    assert _change(rosa, me, role="viewer") == 422
    assert _change(rosa, me, disabled=True) == 422
    assert _temporary(rosa, me) == 422
    assert rosa.get("/api/me").json()["role"] == "admin"


def test_another_3pls_users_are_invisible_and_unchangeable(admin_api):
    rosa = _sign_in("admin@redclay.example")
    hana = _number(admin_api, "admin@harborpoint.example")

    listed = {u["email"] for u in rosa.get("/api/admin/users").json()["users"]}

    assert "admin@harborpoint.example" not in listed
    assert "tide@brands.example" not in listed
    assert "kettle@brands.example" in listed
    assert _change(rosa, hana, disabled=True) == 404
    assert _temporary(rosa, hana) == 404
    assert set(rosa.get("/api/admin/users").json()["brands"]) == {b.id for b in catalog.BRANDS}


def test_only_admins_may_manage_users(admin_api):
    for email in ("supervisor@redclay.example", "viewer@redclay.example", "kettle@brands.example"):
        client = _sign_in(email)
        assert client.get("/api/admin/users").status_code == 403
        assert _add(client).status_code == 403
    assert TestClient(app).get("/api/admin/users").status_code == 401


def test_every_change_is_logged_without_any_password(admin_api):
    rosa = _sign_in("admin@redclay.example")
    added = _add(rosa).json()
    number = added["user"]["user_number"]
    rosa.patch(f"/api/admin/users/{number}", json={"role": "supervisor"}, headers=CSRF)
    rosa.patch(f"/api/admin/users/{number}", json={"disabled": True}, headers=CSRF)
    issued = rosa.post(f"/api/admin/users/{number}/temporary-password", headers=CSRF).json()

    log = rosa.get("/api/admin/changes").json()

    assert [(c["field"], c["old_value"], c["new_value"]) for c in reversed(log)] == [
        ("added", None, "viewer new@redclay.example"),
        ("role", "viewer", "supervisor"),
        ("login", "on", "off"),
        ("password", None, "temporary password issued"),
    ]
    assert {c["subject"] for c in log} == {number}
    assert all(c["changed_by"].startswith("Rosa (USR-") for c in log)
    text = str(log)
    assert added["temporary_password"] not in text
    assert issued["temporary_password"] not in text
    hana = _sign_in("admin@harborpoint.example")
    assert hana.get("/api/admin/changes").json() == []


# --- The database's own walls ------------------------------------------------------------


def _admin(conn, email: str) -> User:
    row = conn.execute(
        "SELECT user_number, email, name, threepl_id, brand_id, role FROM accounts.users "
        "WHERE email = %s",
        (email,),
    ).fetchone()
    return User(*row)


def _desk(admin: User):
    """The admin desk exactly as the API opens it."""
    from dockhand.api.admin import admin_desk

    settings = Settings(
        TEST_AUTH_DATABASE_URL,
        TEST_WEB_DATABASE_URL,
        TEST_APPROVER_DATABASE_URL,
        secure_cookies=False,
        admin_database_url=TEST_TENANT_ADMIN_DATABASE_URL,
    )
    return admin_desk(settings, admin)


def test_the_admin_desk_cannot_read_password_hashes(accounts):
    rosa = _admin(accounts, "admin@redclay.example")
    with pytest.raises(psycopg.errors.InsufficientPrivilege), _desk(rosa) as desk:
        desk.execute("SELECT password_hash FROM accounts.users")


def test_the_admin_desk_cannot_change_its_own_admin_or_another_3pl(accounts):
    rosa = _admin(accounts, "admin@redclay.example")
    with _desk(rosa) as desk:
        mine = desk.execute(
            "UPDATE accounts.users SET role = 'viewer' WHERE user_number = %s",
            (rosa.user_number,),
        )
        assert mine.rowcount == 0
        harbor = desk.execute(
            "UPDATE accounts.users SET disabled_at = now() WHERE threepl_id = %s",
            (catalog.OTHER_THREEPL_ID,),
        )
        assert harbor.rowcount == 0
        seen = desk.execute("SELECT DISTINCT threepl_id FROM accounts.users").fetchall()
        assert seen == [(catalog.THREEPL_ID,)]


def test_the_admin_desk_cannot_move_a_user_to_another_3pls_brand(accounts):
    rosa = _admin(accounts, "admin@redclay.example")
    kettle = _number(accounts, "kettle@brands.example")
    with pytest.raises(psycopg.errors.InsufficientPrivilege), _desk(rosa) as desk:
        desk.execute(
            "UPDATE accounts.users SET brand_id = 'tidewater' WHERE user_number = %s",
            (kettle,),
        )


@pytest.mark.parametrize(
    ("threepl", "brand", "must_change"),
    [
        (catalog.OTHER_THREEPL_ID, None, True),  # another 3PL
        (catalog.THREEPL_ID, "tidewater", True),  # another 3PL's brand
        (catalog.THREEPL_ID, None, False),  # a password the admin would know
    ],
)
def test_the_admin_desk_cannot_add_a_user_outside_the_rules(accounts, threepl, brand, must_change):
    rosa = _admin(accounts, "admin@redclay.example")
    role = "brand_user" if brand else "viewer"
    with pytest.raises(psycopg.errors.InsufficientPrivilege), _desk(rosa) as desk:
        desk.execute(
            "INSERT INTO accounts.users (email, name, password_hash, threepl_id, brand_id, "
            "role, must_change_password) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            ("x@example.com", "X", hash_password(TEST_PASSWORD), threepl, brand, role,
             must_change),
        )  # fmt: skip


def test_the_change_log_is_append_only(accounts):
    rosa = _admin(accounts, "admin@redclay.example")
    with pytest.raises(psycopg.errors.InsufficientPrivilege), _desk(rosa) as desk:
        desk.execute("DELETE FROM accounts.admin_changes")
