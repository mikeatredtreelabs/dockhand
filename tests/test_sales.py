"""Demo requests, setting up a 3PL, and pretend billing (Phase 5 step 5, decision 0024)."""

from datetime import UTC, date, datetime, timedelta

import psycopg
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

from dockhand.accounts.store import User
from dockhand.api.admin import admin_desk
from dockhand.api.main import app
from dockhand.api.settings import Settings, get_settings
from dockhand.approvals.store import load_settings
from dockhand.sales.billing import Plan, next_month_start, price
from dockhand.sales.store import set_up_threepl
from dockhand.warehouse import catalog

CSRF = {"X-Requested-With": "dockhand"}
SETTINGS = Settings(
    TEST_AUTH_DATABASE_URL,
    TEST_WEB_DATABASE_URL,
    TEST_APPROVER_DATABASE_URL,
    secure_cookies=False,
    admin_database_url=TEST_TENANT_ADMIN_DATABASE_URL,
    public_database_url=TEST_PUBLIC_DATABASE_URL,
)
FORM = {
    "name": "Lena Park",
    "email": "Lena@Lakeside.example",
    "company": "Lakeside Logistics",
    "warehouses": 2,
    "message": "We run two buildings and drown in short picks.",
}
TODAY = datetime.now(UTC).date()
THIS_MONTH = TODAY.replace(day=1)
LAST_MONTH = (THIS_MONTH - timedelta(days=1)).replace(day=1)


@pytest.fixture
def api(accounts, approvals, sales):
    app.dependency_overrides[get_settings] = lambda: SETTINGS
    yield sales
    app.dependency_overrides.clear()


def _sign_in(email: str, password: str = TEST_PASSWORD) -> TestClient:
    client = TestClient(app)
    response = client.post(
        "/api/auth/sign-in", json={"email": email, "password": password}, headers=CSRF
    )
    assert response.status_code == 200, response.text
    return client


def _requests(conn) -> list[tuple]:
    conn.commit()  # see what other connections saved
    return conn.execute(
        "SELECT name, email, company, warehouses, message FROM sales.demo_requests"
    ).fetchall()


# --- The public price list (Phase 5 step 6) ----------------------------------------------


def test_anyone_can_read_the_price_plans(api):
    response = TestClient(app).get("/api/plans")
    assert response.status_code == 200
    assert [(p["id"], p["price_cents"], p["included_exceptions"]) for p in response.json()] == [
        ("starter", 49900, 300),
        ("growth", 99900, 1000),
        ("scale", 199900, 3000),
    ]


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE sales.plans SET price_cents = 0",
        "INSERT INTO sales.plans VALUES ('free', 'Free', 0, 1, 0, 9)",
        "SELECT * FROM sales.subscriptions",
    ],
)
def test_the_public_desk_only_reads_the_plans(api, statement):
    with psycopg.connect(TEST_PUBLIC_DATABASE_URL) as public:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            public.execute(statement)


# --- Request a demo ---------------------------------------------------------------------


def test_anyone_can_request_a_demo(api):
    response = TestClient(app).post("/api/demo-requests", json=FORM, headers=CSRF)

    assert (response.status_code, response.json()) == (202, {"received": True})
    assert _requests(api) == [
        ("Lena Park", "lena@lakeside.example", "Lakeside Logistics", 2, FORM["message"])
    ]


def test_a_bot_filling_the_hidden_field_is_thanked_and_ignored(api):
    response = TestClient(app).post(
        "/api/demo-requests", json=FORM | {"website": "http://spam.example"}, headers=CSRF
    )

    assert response.status_code == 202
    assert _requests(api) == []


@pytest.mark.parametrize(
    "change",
    [
        {"email": "not-an-email"},
        {"name": ""},
        {"warehouses": 0},
        {"warehouses": 51},
        {"message": "x" * 1001},
    ],
)
def test_a_bad_form_is_refused(api, change):
    response = TestClient(app).post("/api/demo-requests", json=FORM | change, headers=CSRF)

    assert response.status_code == 422
    assert _requests(api) == []


def test_the_form_needs_the_cross_site_header(api):
    assert TestClient(app).post("/api/demo-requests", json=FORM).status_code == 403


def test_the_database_takes_at_most_30_requests_an_hour(api):
    for n in range(30):
        api.execute(
            "INSERT INTO sales.demo_requests (name, email, company, warehouses) "
            "VALUES (%s, %s, 'Co', 1)",
            (f"Person {n}", f"p{n}@example.com"),
        )
    api.commit()

    response = TestClient(app).post("/api/demo-requests", json=FORM, headers=CSRF)

    assert response.status_code == 429
    assert len(_requests(api)) == 30


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT name, email FROM sales.demo_requests",
        "UPDATE sales.demo_requests SET message = ''",
        "DELETE FROM sales.demo_requests",
        "INSERT INTO sales.demo_requests (name, email, company, warehouses, threepl_id) "
        "VALUES ('a', 'a@b.c', 'c', 1, 'red-clay')",
        "SELECT * FROM sales.subscriptions",
        "SELECT * FROM accounts.users",
    ],
)
def test_the_public_desk_can_only_add_a_request(sales, statement):
    with (
        psycopg.connect(TEST_PUBLIC_DATABASE_URL) as desk,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        desk.execute(statement)


# --- Setting up a 3PL from a request ----------------------------------------------------


def _one_request(conn) -> str:
    TestClient(app).post("/api/demo-requests", json=FORM, headers=CSRF)
    conn.commit()
    return conn.execute("SELECT request_number FROM sales.demo_requests").fetchone()[0]


def test_setting_up_a_3pl_creates_a_cautious_tenant_with_an_admin(api):
    number = _one_request(api)

    user_number, password = set_up_threepl(api, number, "lakeside", TODAY)
    api.commit()  # the test's connection had a transaction open; the command line's doesn't

    lena = _sign_in("lena@lakeside.example", password)
    me = lena.get("/api/me").json()
    assert (me["user_number"], me["threepl_id"], me["role"]) == (user_number, "lakeside", "admin")
    assert me["must_change_password"] is True
    assert load_settings(api, "lakeside").enabled_actions == frozenset()  # all ask a person
    assert api.execute(
        "SELECT monthly_usd FROM dockhand.ai_budgets WHERE threepl_id = 'lakeside'"
    ).fetchone() == (5,)
    assert api.execute(
        "SELECT plan_id, warehouses, effective_from FROM sales.subscriptions "
        "WHERE threepl_id = 'lakeside'"
    ).fetchone() == ("starter", 2, THIS_MONTH)
    assert api.execute(
        "SELECT threepl_id FROM sales.demo_requests WHERE request_number = %s", (number,)
    ).fetchone() == ("lakeside",)


def test_a_request_is_set_up_once_and_failures_leave_nothing_behind(api):
    number = _one_request(api)

    with pytest.raises(ValueError, match="lowercase"):
        set_up_threepl(api, number, "Lakeside Logistics!", TODAY)
    with pytest.raises(ValueError, match="already exists"):
        set_up_threepl(api, number, catalog.THREEPL_ID, TODAY)
    assert api.execute("SELECT count(*) FROM sales.subscriptions").fetchone() == (2,)
    set_up_threepl(api, number, "lakeside", TODAY)
    with pytest.raises(ValueError, match="already been set up"):
        set_up_threepl(api, number, "lakeside-two", TODAY)


def test_an_email_with_a_login_is_refused_and_nothing_is_created(api):
    TestClient(app).post(
        "/api/demo-requests", json=FORM | {"email": "admin@redclay.example"}, headers=CSRF
    )
    api.commit()
    number = api.execute("SELECT request_number FROM sales.demo_requests").fetchone()[0]

    with pytest.raises(ValueError, match="already has a Dockhand login"):
        set_up_threepl(api, number, "lakeside", TODAY)

    assert api.execute(
        "SELECT count(*) FROM warehouse.threepls WHERE id = 'lakeside'"
    ).fetchone() == (0,)


# --- Pretend billing ---------------------------------------------------------------------

STARTER = Plan("starter", "Starter", 49_900, 300, 150)


def test_the_price_is_plain_arithmetic():
    assert price(STARTER, 1, 120) == (300, 49_900, 0, 0, 49_900)
    assert price(STARTER, 1, 310) == (300, 49_900, 10, 1_500, 51_400)
    assert price(STARTER, 2, 610) == (600, 99_800, 10, 1_500, 101_300)


def _run(conn, subject: str, started: datetime, threepl: str = catalog.THREEPL_ID):
    conn.execute(
        "INSERT INTO dockhand.agent_runs (run_id, threepl_id, agent, subject, model, "
        "started_at, ended_at, status, stop_reason, turns, tokens, cost_usd) "
        "VALUES (%s, %s, 'inventory', %s, 'fake', %s, %s, 'completed', 'final_answer', "
        "1, 10, 0.01)",
        (f"R-{subject}-{started:%m%d%H}", threepl, subject, started, started),
    )


def _at(month: date) -> datetime:
    return datetime(month.year, month.month, 1, 12, tzinfo=UTC)


def test_billing_counts_exceptions_handled_each_month(api):
    _run(api, "EXC-000001", _at(THIS_MONTH))
    _run(api, "EXC-000002", _at(THIS_MONTH))
    _run(api, "EXC-000002", _at(THIS_MONTH) + timedelta(hours=1))  # resumed: still one
    _run(api, "MSG-000001", _at(THIS_MONTH))  # a message, not an exception
    _run(api, "EXC-000003", _at(LAST_MONTH))
    _run(api, "EXC-000009", _at(THIS_MONTH), threepl=catalog.OTHER_THREEPL_ID)
    api.commit()

    found = _sign_in("admin@redclay.example").get("/api/admin/billing").json()

    assert (found["current_plan"], found["next_plan"], found["warehouses"]) == (
        "starter",
        "starter",
        1,
    )
    months = [(i["month"], i["handled"], i["total_cents"], i["so_far"]) for i in found["invoices"]]
    assert months[:2] == [
        (THIS_MONTH.isoformat(), 2, 49_900, True),
        (LAST_MONTH.isoformat(), 1, 49_900, False),
    ]
    assert len(months) == 3  # the demo's subscription began two months ago


def test_a_plan_change_starts_next_month_and_is_logged(api):
    rosa = _sign_in("admin@redclay.example")

    changed = rosa.post("/api/admin/billing/plan", json={"plan_id": "growth"}, headers=CSRF)

    assert changed.status_code == 200
    body = changed.json()
    assert (body["current_plan"], body["next_plan"]) == ("starter", "growth")
    assert body["next_month"] == next_month_start(THIS_MONTH).isoformat()
    assert body["invoices"][0]["plan"] == "Starter"  # this month's invoice is unchanged
    log = rosa.get("/api/admin/changes").json()
    assert (log[0]["subject"], log[0]["old_value"]) == ("plan", "Starter")
    assert log[0]["new_value"].startswith("Growth from ")

    back = rosa.post("/api/admin/billing/plan", json={"plan_id": "starter"}, headers=CSRF)
    assert back.json()["next_plan"] == "starter"
    unknown = rosa.post("/api/admin/billing/plan", json={"plan_id": "free"}, headers=CSRF)
    assert unknown.status_code == 422


def test_only_admins_see_billing_and_only_their_own(api):
    _run(api, "EXC-000001", _at(THIS_MONTH))
    api.commit()
    assert _sign_in("supervisor@redclay.example").get("/api/admin/billing").status_code == 403

    hana = _sign_in("admin@harborpoint.example").get("/api/admin/billing").json()

    assert hana["invoices"][0]["handled"] == 0


def _admin(conn, email: str) -> User:
    row = conn.execute(
        "SELECT user_number, email, name, threepl_id, brand_id, role FROM accounts.users "
        "WHERE email = %s",
        (email,),
    ).fetchone()
    return User(*row)


@pytest.mark.parametrize(
    ("statement", "params"),
    [
        # This month's plan, or a past one
        ("UPDATE sales.subscriptions SET plan_id = 'scale'", ()),
        ("INSERT INTO sales.subscriptions VALUES (%s, %s, 'scale', 1)", ("red-clay", THIS_MONTH)),
        # Next month, but with fewer warehouses than agreed
        (
            "INSERT INTO sales.subscriptions VALUES (%s, %s, 'scale', 5)",
            ("red-clay", next_month_start(THIS_MONTH)),
        ),
        # Another 3PL
        (
            "INSERT INTO sales.subscriptions VALUES (%s, %s, 'scale', 1)",
            (catalog.OTHER_THREEPL_ID, next_month_start(THIS_MONTH)),
        ),
        ("UPDATE sales.plans SET price_cents = 0", ()),
        ("SELECT * FROM sales.demo_requests", ()),
        ("SELECT cost_usd FROM dockhand.agent_runs", ()),
    ],
)
def test_the_admin_desk_can_only_choose_next_months_plan(
    accounts, approvals, sales, statement, params
):
    rosa = _admin(accounts, "admin@redclay.example")
    with admin_desk(SETTINGS, rosa) as desk:
        try:
            result = desk.execute(statement, params)
        except psycopg.errors.InsufficientPrivilege:
            return
        assert result.rowcount == 0, statement  # an UPDATE that the policy hides every row from
