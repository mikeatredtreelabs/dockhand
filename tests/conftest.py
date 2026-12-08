"""Shared test fixtures.

Database tests use a separate database, dockhand_test, so running the tests never wipes
the data you are working with in the main dockhand database. The fixture creates that
database if it does not exist.

If PostgreSQL is not running, database tests are skipped locally (start it with
`docker compose up -d`). In CI they fail instead, so a broken database setup is never
silently skipped.
"""

import os
from datetime import UTC, datetime

import psycopg
import pytest

from dockhand.warehouse.db import connect, connect_agent, reset_warehouse

ADMIN_URL = os.environ.get(
    "TEST_ADMIN_DATABASE_URL", "postgresql://dockhand:dockhand@localhost:5433/dockhand"
)
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://dockhand:dockhand@localhost:5433/dockhand_test"
)
TEST_AGENT_DATABASE_URL = os.environ.get(
    "TEST_AGENT_DATABASE_URL",
    "postgresql://dockhand_agent:dockhand_agent@localhost:5433/dockhand_test",
)
START_TIME = datetime(2026, 12, 7, 6, 0, tzinfo=UTC)


def _ensure_test_database() -> None:
    # CREATE DATABASE cannot run inside a transaction, hence autocommit
    with psycopg.connect(ADMIN_URL, autocommit=True, connect_timeout=3) as admin:
        exists = admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = 'dockhand_test'"
        ).fetchone()
        if not exists:
            admin.execute("CREATE DATABASE dockhand_test")


@pytest.fixture(scope="session")
def test_database() -> str:
    try:
        _ensure_test_database()
    except psycopg.OperationalError as error:
        if os.environ.get("CI"):
            raise
        pytest.skip(f"PostgreSQL is not running ({error}). Start it with: docker compose up -d")
    return TEST_DATABASE_URL


@pytest.fixture
def warehouse_conn(test_database):
    """A connection to a freshly reset warehouse with the demo catalog loaded."""
    with connect(test_database) as conn:
        reset_warehouse(conn, START_TIME)
        yield conn


@pytest.fixture
def agent_conn(warehouse_conn):
    """A read-only agent connection to the same freshly reset test warehouse."""
    with connect_agent(TEST_AGENT_DATABASE_URL) as conn:
        yield conn
