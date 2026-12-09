"""The brand portal's API: a brand's own stock, orders and invoices (Phase 5 step 3a,
decision 0022).

The simulator runs one week, so every brand has orders and an invoice. Then each brand user
must see exactly their own, never another brand's or another 3PL's, and never a customer's
name.
"""

from pathlib import Path

import psycopg
import pytest
from conftest import (
    TEST_APPROVER_DATABASE_URL,
    TEST_AUTH_DATABASE_URL,
    TEST_PASSWORD,
    TEST_WEB_DATABASE_URL,
)
from fastapi.testclient import TestClient

from dockhand.accounts.store import User
from dockhand.api import main
from dockhand.api.db import scoped_connection
from dockhand.api.main import app
from dockhand.api.settings import Settings, get_settings
from dockhand.warehouse import catalog
from dockhand.warehouse.simulator import WarehouseSimulator

CSRF = {"X-Requested-With": "dockhand"}


@pytest.fixture
def portal(accounts):
    # The test warehouse starts on Monday 06:00, so its first week closes 162 hours later
    WarehouseSimulator(accounts, seed=7, invoice_error_rate=0.0).run(163)
    accounts.commit()
    app.dependency_overrides[get_settings] = lambda: Settings(
        TEST_AUTH_DATABASE_URL,
        TEST_WEB_DATABASE_URL,
        TEST_APPROVER_DATABASE_URL,
        secure_cookies=False,
    )
    yield accounts
    app.dependency_overrides.clear()


def _client(email: str) -> TestClient:
    client = TestClient(app)
    response = client.post(
        "/api/auth/sign-in", json={"email": email, "password": TEST_PASSWORD}, headers=CSRF
    )
    assert response.status_code == 200
    return client


def test_stock_is_the_brands_own_products_with_their_shelves(portal):
    rows = _client("kettle@brands.example").get("/api/portal/stock").json()

    expected = {p.sku for p in catalog.PRODUCTS if p.brand_id == "kettle-ridge"}
    assert {r["sku"] for r in rows} == expected
    for r in rows:
        assert r["on_hand"] == sum(s["on_hand"] for s in r["shelves"])


def test_orders_are_the_brands_own_without_customer_names(portal):
    client = _client("kettle@brands.example")
    rows = client.get("/api/portal/orders").json()
    mine = portal.execute(
        "SELECT order_number FROM orders WHERE brand_id = 'kettle-ridge'"
    ).fetchall()

    assert rows and {r["order_number"] for r in rows} == {m[0] for m in mine}
    detail = client.get(f"/api/portal/orders/{rows[0]['order_number']}").json()
    assert detail["lines"] and detail["units"] == sum(line["qty"] for line in detail["lines"])
    names = {n[0] for n in portal.execute("SELECT ship_to_name FROM orders").fetchall()}
    assert not any(name in str(detail) or name in str(rows) for name in names)


def test_orders_can_be_filtered_by_status(portal):
    rows = _client("kettle@brands.example").get("/api/portal/orders?status=shipped").json()

    assert rows and {r["status"] for r in rows} == {"shipped"}


def test_invoices_add_up_and_show_credits(portal):
    invoice_number = portal.execute(
        "SELECT invoice_number FROM invoices WHERE brand_id = 'kettle-ridge'"
    ).fetchone()[0]
    portal.execute(
        "INSERT INTO exceptions (threepl_id, brand_id, type, status, invoice_number, details, "
        "created_at) VALUES (%s, 'kettle-ridge', 'billing_dispute', 'open', %s, '[]', now())",
        (catalog.THREEPL_ID, invoice_number),
    )
    portal.execute(
        "INSERT INTO credits (threepl_id, brand_id, invoice_number, line_no, billed_cents, "
        "correct_cents, amount_cents, reason, exception_number, approval_number) "
        "SELECT %s, 'kettle-ridge', %s, 1, 1000, 400, 600, 'Internal reason', "
        "exception_number, 'APR-000009' FROM exceptions WHERE invoice_number = %s",
        (catalog.THREEPL_ID, invoice_number, invoice_number),
    )
    portal.commit()
    client = _client("kettle@brands.example")

    (row,) = [r for r in client.get("/api/portal/invoices").json()]
    detail = client.get(f"/api/portal/invoices/{invoice_number}").json()

    assert row["invoice_number"] == invoice_number and row["credited_cents"] == 600
    assert len(detail["lines"]) == 4
    assert detail["total_cents"] == sum(line["amount_cents"] for line in detail["lines"])
    assert detail["lines"][0]["credited_cents"] == 600
    assert "Internal reason" not in str(detail)  # the agent's reason stays inside the 3PL


def test_another_brands_order_and_invoice_are_not_found(portal):
    order = portal.execute(
        "SELECT order_number FROM orders WHERE brand_id = 'switchgrass'"
    ).fetchone()[0]
    invoice = portal.execute(
        "SELECT invoice_number FROM invoices WHERE brand_id = 'switchgrass'"
    ).fetchone()[0]
    kettle = _client("kettle@brands.example")

    assert kettle.get(f"/api/portal/orders/{order}").status_code == 404
    assert kettle.get(f"/api/portal/invoices/{invoice}").status_code == 404
    assert _client("switch@brands.example").get(f"/api/portal/orders/{order}").status_code == 200


def test_another_3pls_brand_sees_nothing(portal):
    client = _client("tide@brands.example")

    assert client.get("/api/portal/orders").json() == []
    assert client.get("/api/portal/invoices").json() == []
    assert {r["sku"] for r in client.get("/api/portal/stock").json()} <= {
        p.sku for p in catalog.OTHER_PRODUCTS
    }


@pytest.mark.parametrize("email", ["admin@redclay.example", "viewer@redclay.example"])
def test_staff_do_not_use_the_portal(portal, email):
    assert _client(email).get("/api/portal/orders").status_code == 403


def test_brand_users_still_cannot_use_the_console(portal):
    assert _client("kettle@brands.example").get("/api/console/exceptions").status_code == 403


def _brand_user(brand: str) -> User:
    return User("USR-000000", "t@t.example", "T", catalog.THREEPL_ID, brand, "brand_user")


def test_the_line_tables_are_walled_through_their_order_or_invoice(portal):
    def count(brand: str, table: str) -> int:
        with scoped_connection(TEST_WEB_DATABASE_URL, _brand_user(brand)) as conn:
            query = psycopg.sql.SQL("SELECT count(*) FROM warehouse.{}").format(
                psycopg.sql.Identifier(table)
            )
            return conn.execute(query).fetchone()[0]

    for table in ("order_lines", "invoice_lines"):
        everything = portal.execute(
            psycopg.sql.SQL("SELECT count(*) FROM warehouse.{}").format(
                psycopg.sql.Identifier(table)
            )
        ).fetchone()[0]
        kettle, switch = count("kettle-ridge", table), count("switchgrass", table)
        assert 0 < kettle < everything and 0 < switch < everything


def test_the_web_user_cannot_read_customer_names_or_credit_reasons(portal):
    for query in ("SELECT ship_to_name FROM orders", "SELECT reason FROM credits"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with scoped_connection(TEST_WEB_DATABASE_URL, _brand_user("kettle-ridge")) as conn:
                conn.execute(query)


def test_each_router_is_included_once():
    # Step 2a once included the console's router twice; the first copy of each route answers,
    # so nothing broke, but the second was dead weight.
    source = Path(main.__file__).read_text(encoding="utf-8")
    included = [line for line in source.splitlines() if line.startswith("app.include_router(")]

    assert included and len(included) == len(set(included))
