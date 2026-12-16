"""The MCP server at /mcp: tokens, request checks, permissions and the call log
(decision 0030).

The tests speak MCP's JSON-RPC over HTTP, as Claude Code would: `tools/list` to see the
tools, `tools/call` to run one.
"""

import pytest
from conftest import (
    TEST_APPROVER_DATABASE_URL,
    TEST_AUTH_DATABASE_URL,
    TEST_WEB_DATABASE_URL,
)
from fastapi.testclient import TestClient

from dockhand.accounts.tokens import TOKEN_PREFIX, create_token, revoke_token
from dockhand.api.main import app
from dockhand.api.settings import Settings, get_settings
from dockhand.warehouse.simulator import WarehouseSimulator

PROTOCOL = "2025-06-18"
ACCEPT = "application/json, text/event-stream"


def _settings(demo_mode: bool = False) -> Settings:
    return Settings(
        TEST_AUTH_DATABASE_URL,
        TEST_WEB_DATABASE_URL,
        TEST_APPROVER_DATABASE_URL,
        secure_cookies=False,
        demo_mode=demo_mode,
        mcp_allowed_hosts=("testserver",),  # the test client's host name
    )


@pytest.fixture
def warehouse(accounts, approvals):
    """A simulated week of orders, exceptions and one invoice per brand, next to the test
    users, with empty run and approval tables (the staff tools read them)."""
    WarehouseSimulator(accounts, seed=7).run(163)
    accounts.commit()
    return accounts


@pytest.fixture
def client(warehouse):
    app.dependency_overrides[get_settings] = lambda: _settings()
    with TestClient(app) as test_client:  # "with" starts the MCP library (the lifespan)
        yield test_client
    app.dependency_overrides.clear()


def _token(conn, email: str) -> str:
    return create_token(conn, email, "test")[1]


def _post(client: TestClient, token: str | None, method: str, params: dict | None = None, **h):
    headers = {"Accept": ACCEPT, "MCP-Protocol-Version": PROTOCOL, **h}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return client.post("/mcp", json=body, headers=headers)


def _call(client: TestClient, token: str, tool: str, **arguments) -> dict:
    response = _post(client, token, "tools/call", {"name": tool, "arguments": arguments})
    assert response.status_code == 200, response.text
    return response.json()["result"]


def _first(conn, sql: str, *params):
    return conn.execute(sql, params).fetchone()[0]


# --- What an assistant sees -----------------------------------------------------------


def test_the_six_read_only_tools_are_listed(client, warehouse):
    response = _post(client, _token(warehouse, "viewer@redclay.example"), "tools/list")

    tools = {t["name"]: t for t in response.json()["result"]["tools"]}
    assert set(tools) == {
        "list_open_exceptions",
        "get_exception",
        "list_waiting_approvals",
        "get_order",
        "get_stock",
        "get_invoice",
    }
    assert all(t["annotations"]["readOnlyHint"] for t in tools.values())
    # The number format is in the input rules, so the model knows what an order number is
    assert tools["get_order"]["inputSchema"]["properties"]["order_number"]["pattern"]


def test_a_staff_member_reads_an_order_of_any_brand_at_their_3pl(client, warehouse):
    number = _first(warehouse, "SELECT order_number FROM warehouse.orders LIMIT 1")
    token = _token(warehouse, "viewer@redclay.example")

    result = _call(client, token, "get_order", order_number=number)

    assert not result["isError"]
    order = result["structuredContent"]
    assert order["order_number"] == number and order["lines"]
    assert "customer_name" not in order  # never read


def test_a_brand_user_reads_their_own_invoice(client, warehouse):
    number = _first(
        warehouse,
        "SELECT invoice_number FROM warehouse.invoices WHERE brand_id = 'kettle-ridge' LIMIT 1",
    )
    token = _token(warehouse, "kettle@brands.example")

    invoice = _call(client, token, "get_invoice", invoice_number=number)["structuredContent"]

    assert invoice["brand_id"] == "kettle-ridge" and invoice["lines"]
    assert invoice["total_cents"] == sum(line["amount_cents"] for line in invoice["lines"])


# --- Who is calling -------------------------------------------------------------------


def test_no_token_or_a_made_up_one_is_refused(client):
    assert _post(client, None, "tools/list").status_code == 401
    assert _post(client, TOKEN_PREFIX + "x" * 43, "tools/list").status_code == 401
    assert _post(client, "not-a-token", "tools/list").status_code == 401
    assert "bearer" in _post(client, None, "tools/list").headers["www-authenticate"].lower()


def test_the_session_cookie_is_not_enough(client, warehouse):
    client.cookies.set("dockhand_session", "x" * 43)
    assert _post(client, None, "tools/list").status_code == 401


@pytest.mark.parametrize("what", ["revoked", "expired", "password_changed", "user_disabled"])
def test_a_token_that_should_no_longer_work_is_refused(client, warehouse, what):
    number, token = create_token(warehouse, "viewer@redclay.example", "test")
    assert _post(client, token, "tools/list").status_code == 200

    if what == "revoked":
        revoke_token(warehouse, number)
    elif what == "expired":
        warehouse.execute(
            "UPDATE accounts.access_tokens SET created_at = now() - interval '2 days', "
            "expires_at = now() - interval '1 day' WHERE token_number = %s",
            (number,),
        )
    elif what == "password_changed":
        warehouse.execute(
            "UPDATE accounts.users SET password_version = password_version + 1 "
            "WHERE email = 'viewer@redclay.example'"
        )
    else:
        warehouse.execute(
            "UPDATE accounts.users SET disabled_at = now() WHERE email = 'viewer@redclay.example'"
        )
    warehouse.commit()

    assert _post(client, token, "tools/list").status_code == 401


def test_a_token_is_stored_only_as_its_fingerprint(warehouse):
    number, token = create_token(warehouse, "viewer@redclay.example", "test")

    stored = _first(
        warehouse, "SELECT token_hash FROM accounts.access_tokens WHERE token_number = %s", number
    )

    assert token.startswith(TOKEN_PREFIX) and token not in stored and len(stored) == 64


def test_tokens_have_a_label_and_a_limited_lifetime(warehouse):
    from datetime import timedelta

    with pytest.raises(ValueError):
        create_token(warehouse, "viewer@redclay.example", "  ")
    with pytest.raises(ValueError):
        create_token(warehouse, "viewer@redclay.example", "test", timedelta(days=365))
    with pytest.raises(ValueError):
        create_token(warehouse, "nobody@redclay.example", "test")


# --- Where the request came from -----------------------------------------------------


def test_a_browser_request_is_refused(client, warehouse):
    token = _token(warehouse, "viewer@redclay.example")

    response = _post(client, token, "tools/list", Origin="https://evil.example")

    assert response.status_code == 403


def test_an_unknown_host_is_refused(warehouse):
    app.dependency_overrides[get_settings] = lambda: _settings()
    try:
        with TestClient(app, base_url="http://attacker.example") as other:
            response = _post(other, _token(warehouse, "viewer@redclay.example"), "tools/list")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 421


def test_the_live_demo_takes_no_personal_access_tokens(warehouse):
    # Only OAuth keys work there (decision 0031, tests/test_mcp_oauth.py)
    app.dependency_overrides[get_settings] = lambda: _settings(demo_mode=True)
    try:
        with TestClient(app) as demo:
            response = _post(demo, _token(warehouse, "viewer@redclay.example"), "tools/list")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 401


# --- The person's permissions ---------------------------------------------------------


def test_a_brand_user_sees_only_their_brand(client, warehouse):
    theirs = _first(
        warehouse,
        "SELECT order_number FROM warehouse.orders WHERE brand_id = 'kettle-ridge' LIMIT 1",
    )
    other = _first(
        warehouse,
        "SELECT order_number FROM warehouse.orders WHERE brand_id = 'switchgrass' LIMIT 1",
    )
    token = _token(warehouse, "kettle@brands.example")

    assert not _call(client, token, "get_order", order_number=theirs)["isError"]
    refused = _call(client, token, "get_order", order_number=other)
    assert refused["isError"] and "Nothing by that number" in refused["content"][0]["text"]

    stock = _call(client, token, "get_stock")["structuredContent"]["shelves"]
    assert stock and {s["brand_id"] for s in stock} == {"kettle-ridge"}
    exceptions = _call(client, token, "list_open_exceptions")["structuredContent"]["exceptions"]
    assert {e["brand_id"] for e in exceptions} <= {"kettle-ridge"}


def test_another_3pl_sees_none_of_red_clays_data(client, warehouse):
    order = _first(warehouse, "SELECT order_number FROM warehouse.orders LIMIT 1")
    invoice = _first(warehouse, "SELECT invoice_number FROM warehouse.invoices LIMIT 1")
    token = _token(warehouse, "admin@harborpoint.example")

    assert _call(client, token, "get_order", order_number=order)["isError"]
    assert _call(client, token, "get_invoice", invoice_number=invoice)["isError"]
    exceptions = _call(client, token, "list_open_exceptions")["structuredContent"]["exceptions"]
    assert all(e["brand_id"] == "tidewater" for e in exceptions)


def test_staff_tools_are_refused_to_a_brand_user(client, warehouse):
    token = _token(warehouse, "kettle@brands.example")

    refused = _call(client, token, "list_waiting_approvals")

    assert refused["isError"] and "role does not allow" in refused["content"][0]["text"]


def test_a_temporary_password_must_be_changed_first(client, warehouse):
    warehouse.execute(
        "UPDATE accounts.users SET must_change_password = true "
        "WHERE email = 'viewer@redclay.example'"
    )
    warehouse.commit()
    token = _token(warehouse, "viewer@redclay.example")

    refused = _call(client, token, "get_stock")

    assert refused["isError"] and "new password" in refused["content"][0]["text"]


def test_inputs_in_the_wrong_format_never_reach_the_database(client, warehouse):
    token = _token(warehouse, "viewer@redclay.example")

    result = _call(client, token, "get_order", order_number="ORD-1' OR '1'='1")

    assert result["isError"]
    assert _first(warehouse, "SELECT count(*) FROM accounts.mcp_calls") == 0


# --- The call log ---------------------------------------------------------------------


def test_every_call_is_logged_without_the_token(client, warehouse):
    number, token = create_token(warehouse, "kettle@brands.example", "test")
    order = _first(
        warehouse,
        "SELECT order_number FROM warehouse.orders WHERE brand_id = 'switchgrass' LIMIT 1",
    )

    _call(client, token, "get_stock", sku="KRC-HOUSE-12")
    _call(client, token, "get_order", order_number=order)
    _call(client, token, "list_waiting_approvals")

    rows = warehouse.execute(
        "SELECT token_number, threepl_id, tool, inputs, outcome FROM accounts.mcp_calls "
        "ORDER BY called_at"
    ).fetchall()
    assert [(r[2], r[4]) for r in rows] == [
        ("get_stock", "ok"),
        ("get_order", "not_found"),
        ("list_waiting_approvals", "refused"),
    ]
    assert rows[0][0] == number and rows[0][3] == {"sku": "KRC-HOUSE-12"}
    assert token not in str(rows)


def test_the_login_desk_can_add_to_the_log_but_not_change_it(auth_conn):
    import psycopg

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        auth_conn.execute("DELETE FROM accounts.mcp_calls")
    # It may revoke a token (the Tokens page), never extend one; un-revoking is refused by
    # the table's trigger (test_tokens_page.py)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        auth_conn.execute("UPDATE accounts.access_tokens SET expires_at = now()")


def test_staff_read_an_exception_and_the_approvals_waiting(client, warehouse):
    number = _first(
        warehouse, "SELECT exception_number FROM warehouse.exceptions WHERE status = 'open' LIMIT 1"
    )
    token = _token(warehouse, "supervisor@redclay.example")

    detail = _call(client, token, "get_exception", exception_number=number)["structuredContent"]
    approvals = _call(client, token, "list_waiting_approvals")

    assert detail["exception"]["exception_number"] == number
    assert detail["exception"]["state"] == "not_yet_worked"  # no agent has run in this test
    assert not approvals["isError"] and approvals["structuredContent"]["approvals"] == []


# --- Call limits (decision 0031) -----------------------------------------------------


def _log_calls(conn, token_number: str, count: int, ago: str = "0 seconds") -> None:
    """Add `count` earlier calls for a token straight into the log, `ago` in the past."""
    conn.execute(
        "INSERT INTO accounts.mcp_calls "
        "(user_number, token_number, threepl_id, tool, inputs, outcome, called_at) "
        "SELECT 'USR-000002', %s, 'red-clay', 'get_stock', '{}', 'ok', now() - %s::interval "
        "FROM generate_series(1, %s)",
        (token_number, ago, count),
    )
    conn.commit()


def test_a_token_over_its_minute_limit_waits(client, warehouse):
    number, token = create_token(warehouse, "viewer@redclay.example", "test")
    _log_calls(warehouse, number, 29)

    assert not _call(client, token, "get_stock")["isError"]  # the 30th call in the minute
    limited = _call(client, token, "get_stock")

    assert limited["isError"] and "Try again in about" in limited["content"][0]["text"]
    outcomes = warehouse.execute(
        "SELECT outcome FROM accounts.mcp_calls WHERE token_number = %s ORDER BY called_at DESC "
        "LIMIT 2",
        (number,),
    ).fetchall()
    assert [o for (o,) in outcomes] == ["limited", "ok"]


def test_the_day_limit_counts_older_calls_and_other_tokens_are_not_affected(client, warehouse):
    number, token = create_token(warehouse, "viewer@redclay.example", "test")
    _log_calls(warehouse, number, 500, ago="2 hours")
    other = _token(warehouse, "viewer@redclay.example")

    assert _call(client, token, "get_stock")["isError"]
    assert not _call(client, other, "get_stock")["isError"]


def test_calls_refused_for_the_limit_do_not_count(warehouse):
    from dockhand.accounts.tokens import wait_before_next_call

    number, _ = create_token(warehouse, "viewer@redclay.example", "test")
    _log_calls(warehouse, number, 29)
    warehouse.execute(
        "UPDATE accounts.mcp_calls SET outcome = 'limited' WHERE token_number = %s "
        "AND ctid IN (SELECT ctid FROM accounts.mcp_calls WHERE token_number = %s LIMIT 5)",
        (number, number),
    )
    warehouse.commit()

    assert wait_before_next_call(warehouse, number) is None  # 24 counted, 6 left


def test_the_login_desk_reads_only_when_each_call_was_made(auth_conn):
    import psycopg

    auth_conn.execute("SELECT token_number, outcome, called_at FROM accounts.mcp_calls")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        auth_conn.execute("SELECT inputs FROM accounts.mcp_calls")
