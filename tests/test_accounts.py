"""Users, passwords, sign-in, lockout and sessions (accounts/, decision 0019)."""

import psycopg
import pytest
from conftest import TEST_PASSWORD

from dockhand.accounts import store
from dockhand.accounts.passwords import WeakPassword, hash_password, verify_password
from dockhand.accounts.roles import allowed
from dockhand.warehouse import catalog


def test_a_password_is_stored_only_as_a_salted_hash():
    first, second = hash_password(TEST_PASSWORD), hash_password(TEST_PASSWORD)

    assert TEST_PASSWORD not in first
    assert first.startswith("$argon2id$")
    assert first != second  # each hash has its own random salt
    assert verify_password(first, TEST_PASSWORD)
    assert not verify_password(first, "wrong password!!")
    assert not verify_password(None, TEST_PASSWORD)  # no such account


def test_short_passwords_are_refused():
    with pytest.raises(WeakPassword):
        hash_password("short")


def test_a_brand_user_must_belong_to_a_brand_of_their_own_3pl(accounts):
    with pytest.raises(ValueError):
        store.add_user(
            accounts,
            email="x@y.example",
            name="X",
            password=TEST_PASSWORD,
            threepl_id=catalog.THREEPL_ID,
            role="brand_user",
            brand_id="tidewater",
        )
    with pytest.raises(ValueError):
        store.add_user(
            accounts,
            email="x@y.example",
            name="X",
            password=TEST_PASSWORD,
            threepl_id=catalog.THREEPL_ID,
            role="brand_user",
        )
    with pytest.raises(ValueError):
        store.add_user(
            accounts,
            email="x@y.example",
            name="X",
            password=TEST_PASSWORD,
            threepl_id=catalog.THREEPL_ID,
            role="supervisor",
            brand_id="barkwell",
        )


def test_sign_in_opens_a_session_stored_only_as_a_fingerprint(auth_conn, accounts):
    token, user = store.sign_in(auth_conn, "  Admin@RedClay.example ", TEST_PASSWORD)

    assert user.role == "admin" and user.threepl_id == catalog.THREEPL_ID
    assert store.session_user(auth_conn, token) == user
    stored = accounts.execute("SELECT token_hash FROM accounts.sessions").fetchall()
    assert len(stored) == 1 and token not in stored[0][0]


def test_a_wrong_password_and_an_unknown_email_are_refused_alike(auth_conn):
    with pytest.raises(store.SignInRefused):
        store.sign_in(auth_conn, "admin@redclay.example", "not the password")
    with pytest.raises(store.SignInRefused):
        store.sign_in(auth_conn, "nobody@redclay.example", TEST_PASSWORD)


def test_five_wrong_passwords_lock_the_email_even_for_the_right_one(auth_conn, accounts):
    for _ in range(store.MAX_FAILED_ATTEMPTS):
        with pytest.raises(store.SignInRefused):
            store.sign_in(auth_conn, "viewer@redclay.example", "not the password")

    with pytest.raises(store.TooManyAttempts):
        store.sign_in(auth_conn, "viewer@redclay.example", TEST_PASSWORD)
    # Other people are not affected
    store.sign_in(auth_conn, "admin@redclay.example", TEST_PASSWORD)

    # Once the failures are older than the window, the right password works again
    accounts.execute(
        "UPDATE accounts.login_attempts SET attempted_at = now() - interval '16 minutes'"
    )
    accounts.commit()
    store.sign_in(auth_conn, "viewer@redclay.example", TEST_PASSWORD)


def test_unknown_emails_lock_too_so_the_lockout_reveals_nothing(auth_conn):
    for _ in range(store.MAX_FAILED_ATTEMPTS):
        with pytest.raises(store.SignInRefused):
            store.sign_in(auth_conn, "nobody@redclay.example", "guess guess guess")
    with pytest.raises(store.TooManyAttempts):
        store.sign_in(auth_conn, "nobody@redclay.example", "guess guess guess")


def test_disabling_a_user_ends_their_sessions_and_stops_sign_in(auth_conn, accounts):
    token, _ = store.sign_in(auth_conn, "viewer@redclay.example", TEST_PASSWORD)

    assert store.disable_user(accounts, "viewer@redclay.example")

    assert store.session_user(auth_conn, token) is None
    with pytest.raises(store.SignInRefused):
        store.sign_in(auth_conn, "viewer@redclay.example", TEST_PASSWORD)


@pytest.mark.parametrize(
    "change",
    [
        "expires_at = now() - interval '1 second'",  # past its 12 hours
        "last_seen_at = now() - interval '3 hours'",  # unused for too long
        "ended_at = now()",  # signed out
    ],
)
def test_ended_sessions_stop_working(auth_conn, accounts, change):
    token, _ = store.sign_in(auth_conn, "admin@redclay.example", TEST_PASSWORD)
    accounts.execute(f"UPDATE accounts.sessions SET {change}")  # noqa: S608 - fixed test text
    accounts.commit()

    assert store.session_user(auth_conn, token) is None


def test_sign_out_ends_the_session(auth_conn):
    token, _ = store.sign_in(auth_conn, "admin@redclay.example", TEST_PASSWORD)

    store.sign_out(auth_conn, token)

    assert store.session_user(auth_conn, token) is None


def test_the_login_desk_cannot_read_warehouse_data_or_change_users(auth_conn):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        auth_conn.execute("SELECT count(*) FROM warehouse.inventory")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        auth_conn.execute("UPDATE accounts.users SET role = 'admin'")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        auth_conn.execute("UPDATE accounts.sessions SET expires_at = now()")


def test_roles_get_only_the_permissions_listed():
    assert allowed("admin", "manage_tenant")
    assert not allowed("supervisor", "manage_tenant")
    assert allowed("supervisor", "decide_approvals")
    assert not allowed("account_manager", "decide_approvals")
    assert not allowed("viewer", "decide_brand_matters")
    assert allowed("brand_user", "use_brand_portal")
    assert not allowed("brand_user", "view_console")
    assert not allowed("admin", "no_such_permission")
