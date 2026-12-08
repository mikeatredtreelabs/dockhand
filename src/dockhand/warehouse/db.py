"""Connect to PostgreSQL and set up the warehouse tables.

We use psycopg with plain SQL rather than an ORM (a library that turns tables into Python
classes), so every query is visible and easy to explain. See docs/decisions/0002.
"""

import os
from datetime import datetime
from pathlib import Path

import psycopg

from dockhand.warehouse import catalog

# Matches docker-compose.yml and .env.example
DEFAULT_DATABASE_URL = "postgresql://dockhand:dockhand@localhost:5433/dockhand"

# The read-only user the agents' tools log in as (created in schema.sql)
DEFAULT_AGENT_DATABASE_URL = (
    "postgresql://dockhand_agent:dockhand_agent@localhost:5433/dockhand"  # local only
)

# The user that records agent runs: add and read run rows only (created in runs/schema.sql)
DEFAULT_RECORDER_DATABASE_URL = (
    "postgresql://dockhand_recorder:dockhand_recorder@localhost:5433/dockhand"  # local only
)

SCHEMA_FILE = Path(__file__).with_name("schema.sql")


def connect(database_url: str | None = None) -> psycopg.Connection:
    """Open a connection. Uses DATABASE_URL from the environment if no URL is given."""
    url = database_url or os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    # search_path tells PostgreSQL to look for tables in the "warehouse" schema. "public"
    # holds the pgvector extension's vector type and its distance operators.
    return psycopg.connect(url, options="-c search_path=warehouse,public")


def connect_agent(database_url: str | None = None) -> psycopg.Connection:
    """Open a connection for agent tools: the read-only user, in a read-only session.

    Uses AGENT_DATABASE_URL from the environment if no URL is given. Two locks on writing:
    the dockhand_agent user has only SELECT permission, and the session itself refuses
    any write.
    """
    url = database_url or os.environ.get("AGENT_DATABASE_URL", DEFAULT_AGENT_DATABASE_URL)
    return psycopg.connect(
        url,
        options="-c search_path=warehouse,public -c default_transaction_read_only=on",
        autocommit=True,  # each read stands alone; nothing is left open between tool calls
    )


def connect_recorder(database_url: str | None = None) -> psycopg.Connection:
    """Open a connection for recording agent runs, as the dockhand_recorder user.

    Uses RECORDER_DATABASE_URL from the environment if no URL is given. That user can read
    budgets and add run rows, nothing else.
    """
    url = database_url or os.environ.get("RECORDER_DATABASE_URL", DEFAULT_RECORDER_DATABASE_URL)
    return psycopg.connect(url, autocommit=True)  # each run's row is saved on its own


def reset_warehouse(conn: psycopg.Connection, start_time: datetime) -> None:
    """Drop and recreate every warehouse table, then load the demo catalog.

    This deletes all warehouse data. It runs in one transaction, so it either fully
    succeeds or changes nothing.
    """
    with conn.transaction():
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        _load_catalog(conn)
        conn.execute(
            "INSERT INTO simulator_clock (id, sim_time, steps) VALUES (1, %s, 0)",
            (start_time,),
        )


def _load_catalog(conn: psycopg.Connection) -> None:
    conn.execute(
        "INSERT INTO threepls (id, name) VALUES (%s, %s)",
        (catalog.THREEPL_ID, catalog.THREEPL_NAME),
    )
    for brand in catalog.BRANDS:
        conn.execute(
            """
            INSERT INTO brands (id, threepl_id, name, shortage_tolerance_pct, handling_rules)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (
                brand.id,
                catalog.THREEPL_ID,
                brand.name,
                brand.shortage_tolerance_pct,
                brand.handling_rules,
            ),
        )
    for product in catalog.PRODUCTS:
        conn.execute(
            """
            INSERT INTO products
                (sku, threepl_id, brand_id, description, unit_cost_cents, case_qty, home_location)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                product.sku,
                catalog.THREEPL_ID,
                product.brand_id,
                product.description,
                product.unit_cost_cents,
                product.case_qty,
                product.home_location,
            ),
        )
        conn.execute(
            """
            INSERT INTO inventory (sku, location, threepl_id, brand_id, on_hand)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (
                product.sku,
                product.home_location,
                catalog.THREEPL_ID,
                product.brand_id,
                product.starting_on_hand,
            ),
        )
