"""The tenant walls in the database: row-level security for the web user (decision 0019).

These tests query as dockhand_web directly, with no WHERE clause on the 3PL or brand, so
only the database's own policies stand between one tenant and another.
"""

import psycopg
import pytest
from conftest import START_TIME, TEST_WEB_DATABASE_URL
from psycopg.types.json import Jsonb

from dockhand.accounts.store import User
from dockhand.api.db import scoped_connection
from dockhand.warehouse import catalog


def _user(threepl: str, role: str = "admin", brand: str | None = None) -> User:
    return User("USR-000000", "t@t.example", "T", threepl, brand, role)


RED_CLAY = _user(catalog.THREEPL_ID)
HARBOR_POINT = _user(catalog.OTHER_THREEPL_ID)
KETTLE_RIDGE = _user(catalog.THREEPL_ID, "brand_user", "kettle-ridge")


@pytest.fixture
def exceptions(warehouse_conn):
    """One open exception per brand, at both 3PLs."""
    for threepl, brands in (
        (catalog.THREEPL_ID, catalog.BRANDS),
        (catalog.OTHER_THREEPL_ID, catalog.OTHER_BRANDS),
    ):
        for brand in brands:
            warehouse_conn.execute(
                "INSERT INTO exceptions (threepl_id, brand_id, type, status, details, "
                "created_at) VALUES (%s, %s, 'damage', 'open', %s, %s)",
                (threepl, brand.id, Jsonb([]), START_TIME),
            )
    warehouse_conn.commit()


def _brands_seen(user: User, table: str = "exceptions") -> set[str]:
    with scoped_connection(TEST_WEB_DATABASE_URL, user) as conn:
        column = "id" if table == "brands" else "brand_id"
        rows = conn.execute(
            psycopg.sql.SQL("SELECT DISTINCT {} FROM {}").format(
                psycopg.sql.Identifier(column), psycopg.sql.Identifier(table)
            )
        ).fetchall()
    return {row[0] for row in rows}


@pytest.mark.parametrize("table", ["brands", "products", "inventory", "exceptions"])
def test_each_3pl_sees_only_its_own_rows(exceptions, table):
    assert _brands_seen(RED_CLAY, table) == {b.id for b in catalog.BRANDS}
    assert _brands_seen(HARBOR_POINT, table) == {b.id for b in catalog.OTHER_BRANDS}


@pytest.mark.parametrize("table", ["brands", "products", "inventory", "exceptions"])
def test_a_brand_user_sees_only_their_brand(exceptions, table):
    assert _brands_seen(KETTLE_RIDGE, table) == {"kettle-ridge"}


def test_a_brand_user_with_no_brand_sees_nothing(exceptions):
    assert _brands_seen(_user(catalog.THREEPL_ID, "brand_user", None)) == set()


def test_a_connection_that_never_set_its_scope_sees_nothing(exceptions):
    with psycopg.connect(TEST_WEB_DATABASE_URL, options="-c search_path=warehouse") as conn:
        assert conn.execute("SELECT count(*) FROM exceptions").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM threepls").fetchone()[0] == 0


def test_the_scope_ends_with_the_transaction(exceptions):
    with psycopg.connect(TEST_WEB_DATABASE_URL, options="-c search_path=warehouse") as conn:
        with conn.transaction():
            conn.execute(
                "SELECT set_config('dockhand.threepl_id', %s, true), "
                "set_config('dockhand.brand_id', '*', true)",
                (catalog.THREEPL_ID,),
            )
            assert conn.execute("SELECT count(*) FROM exceptions").fetchone()[0] == 3
        assert conn.execute("SELECT count(*) FROM exceptions").fetchone()[0] == 0


def test_the_web_user_cannot_write_or_read_accounts_and_runs(exceptions, accounts):
    with scoped_connection(TEST_WEB_DATABASE_URL, RED_CLAY) as conn:
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            conn.execute("UPDATE inventory SET on_hand = 0")
    with psycopg.connect(TEST_WEB_DATABASE_URL) as conn:
        for query in (
            "UPDATE warehouse.inventory SET on_hand = 0",
            "SELECT * FROM accounts.users",
            "SELECT * FROM warehouse.orders",  # not granted until a page needs it
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(query)
            conn.rollback()


def test_every_warehouse_table_with_a_3pl_has_row_level_security(warehouse_conn):
    unwalled = warehouse_conn.execute(
        """
        SELECT c.relname
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN information_schema.columns col
          ON col.table_schema = n.nspname AND col.table_name = c.relname
        WHERE n.nspname = 'warehouse' AND c.relkind = 'r'
          AND col.column_name = 'threepl_id' AND NOT c.relrowsecurity
        """
    ).fetchall()

    assert unwalled == []


def test_every_table_the_web_users_can_read_has_row_level_security(
    approvals, sales, warehouse_conn
):
    unwalled = warehouse_conn.execute(
        """
        SELECT DISTINCT g.table_schema || '.' || g.table_name
        FROM information_schema.table_privileges g
        JOIN pg_namespace n ON n.nspname = g.table_schema
        JOIN pg_class c ON c.relnamespace = n.oid AND c.relname = g.table_name
        WHERE g.grantee IN ('dockhand_web', 'dockhand_approver', 'dockhand_portal',
                            'dockhand_admin', 'dockhand_public')
          AND NOT c.relrowsecurity
        UNION
        SELECT DISTINCT g.table_schema || '.' || g.table_name
        FROM information_schema.column_privileges g
        JOIN pg_namespace n ON n.nspname = g.table_schema
        JOIN pg_class c ON c.relnamespace = n.oid AND c.relname = g.table_name
        WHERE g.grantee IN ('dockhand_web', 'dockhand_approver', 'dockhand_portal',
                            'dockhand_admin', 'dockhand_public')
          AND NOT c.relrowsecurity
        """
    ).fetchall()

    # The simulated clock holds no tenant's data, and an instructions version is the same
    # text for every 3PL (it is the agent's instructions, not anything a 3PL wrote); the
    # price plans are the same for every 3PL too
    assert {row[0] for row in unwalled} == {
        "warehouse.simulator_clock",
        "dockhand.instruction_versions",
        "sales.plans",
    }
