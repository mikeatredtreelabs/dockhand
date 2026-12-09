"""Connect to PostgreSQL and set up the warehouse tables.

We use psycopg with plain SQL rather than an ORM (a library that turns tables into Python
classes), so every query is visible and easy to explain. See docs/decisions/0002.
"""

import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg

from dockhand.tenancy import ensure_tenancy
from dockhand.warehouse import catalog

# Matches docker-compose.yml and .env.example
DEFAULT_DATABASE_URL = "postgresql://dockhand:dockhand@localhost:5433/dockhand"

# The read-only user the agents' tools log in as (created in schema.sql)
DEFAULT_AGENT_DATABASE_URL = (
    "postgresql://dockhand_agent:dockhand_agent@localhost:5433/dockhand"  # local only
)

# The user for tools that change the warehouse: add adjustments and recount requests,
# change inventory.on_hand, nothing else (created in schema.sql)
DEFAULT_ACTOR_DATABASE_URL = (
    "postgresql://dockhand_actor:dockhand_actor@localhost:5433/dockhand"  # local only
)

# The user that records agent runs: add and read run rows only (created in runs/schema.sql)
DEFAULT_RECORDER_DATABASE_URL = (
    "postgresql://dockhand_recorder:dockhand_recorder@localhost:5433/dockhand"  # local only
)

# The longest one agent query may take, in milliseconds. A slow warehouse system gets its
# query cancelled and the tool retried (component 6), instead of using the whole run's time.
AGENT_STATEMENT_TIMEOUT_MS = 5000

# The longest opening an agent connection may take, in seconds
AGENT_CONNECT_TIMEOUT_S = 5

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
    any write. Every query is cancelled after AGENT_STATEMENT_TIMEOUT_MS.
    """
    url = database_url or os.environ.get("AGENT_DATABASE_URL", DEFAULT_AGENT_DATABASE_URL)
    return psycopg.connect(
        url,
        options=(
            "-c search_path=warehouse,public -c default_transaction_read_only=on "
            f"-c statement_timeout={AGENT_STATEMENT_TIMEOUT_MS}"
        ),
        autocommit=True,  # each read stands alone; nothing is left open between tool calls
        connect_timeout=AGENT_CONNECT_TIMEOUT_S,
    )


def connect_actor(database_url: str | None = None) -> psycopg.Connection:
    """Open a connection for tools that change the warehouse, as the dockhand_actor user.

    Uses ACTOR_DATABASE_URL from the environment if no URL is given. That user can only add
    adjustments and recount requests and change inventory.on_hand. Each tool makes its
    checks and its writes in one transaction, so they happen together or not at all. The
    same query time limit as the agent's applies.
    """
    url = database_url or os.environ.get("ACTOR_DATABASE_URL", DEFAULT_ACTOR_DATABASE_URL)
    return psycopg.connect(
        url,
        options=(
            f"-c search_path=warehouse,public -c statement_timeout={AGENT_STATEMENT_TIMEOUT_MS}"
        ),
        autocommit=True,  # outside a tool's own transaction, nothing is left open
        connect_timeout=AGENT_CONNECT_TIMEOUT_S,
    )


class AgentConnection:
    """The agent tools' database connection, reopened after it is lost.

    A dropped connection stays broken, so retrying a query on it fails every time. When a
    query fails because of the connection, the tools call `reset()`, and the next query
    opens a fresh one: the same read-only user, with the same settings (component 6).
    """

    def __init__(self, open_connection: Callable[[], psycopg.Connection] = connect_agent):
        self._open = open_connection
        self._conn: psycopg.Connection | None = None

    def execute(self, query: Any, params: Any = None) -> psycopg.Cursor:
        return self._connection().execute(query, params)

    def transaction(self) -> Any:
        """Group several queries so they all happen or none do (used by acting tools)."""
        return self._connection().transaction()

    def _connection(self) -> psycopg.Connection:
        if self._conn is None or self._conn.closed:
            self._conn = self._open()
        return self._conn

    def reset(self) -> None:
        """Throw away the current connection; the next query opens a new one."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def close(self) -> None:
        self.reset()

    def __enter__(self) -> "AgentConnection":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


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

    It also deletes Dockhand's records about messages (routes, hand-offs, escalations and
    replies, messages/schema.sql), if those tables exist: the messages are gone, and their
    numbers start again at MSG-000001, so an old record would otherwise claim a new message
    with the same number.
    """
    with conn.transaction():
        ensure_tenancy(conn)
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        if conn.execute("SELECT to_regclass('dockhand.brand_replies')").fetchone()[0]:
            conn.execute(
                "TRUNCATE dockhand.brand_replies, dockhand.escalations, "
                "dockhand.message_handoffs, dockhand.message_routes"
            )
        _load_catalog(conn)
        conn.execute(
            "INSERT INTO simulator_clock (id, sim_time, steps) VALUES (1, %s, 0)",
            (start_time,),
        )


def _load_catalog(conn: psycopg.Connection) -> None:
    """Load both demo 3PLs: Red Clay, which the simulator runs, and the quiet Harbor Point."""
    _load_threepl(
        conn,
        catalog.THREEPL_ID,
        catalog.THREEPL_NAME,
        catalog.BRANDS,
        catalog.PRODUCTS,
        catalog.RATE_CARDS,
    )
    _load_threepl(
        conn,
        catalog.OTHER_THREEPL_ID,
        catalog.OTHER_THREEPL_NAME,
        catalog.OTHER_BRANDS,
        catalog.OTHER_PRODUCTS,
        catalog.OTHER_RATE_CARDS,
    )
    for sku, (location, units) in catalog.RESERVE_STOCK.items():
        brand_id = next(p.brand_id for p in catalog.PRODUCTS if p.sku == sku)
        conn.execute(
            """
            INSERT INTO inventory (sku, location, threepl_id, brand_id, on_hand)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (sku, location, catalog.THREEPL_ID, brand_id, units),
        )


def _load_threepl(
    conn: psycopg.Connection,
    threepl_id: str,
    name: str,
    brands: tuple[catalog.Brand, ...],
    products: tuple[catalog.Product, ...],
    rate_cards: tuple[catalog.RateCard, ...],
) -> None:
    conn.execute("INSERT INTO threepls (id, name) VALUES (%s, %s)", (threepl_id, name))
    for brand in brands:
        conn.execute(
            """
            INSERT INTO brands (id, threepl_id, name, shortage_tolerance_pct, handling_rules)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (brand.id, threepl_id, brand.name, brand.shortage_tolerance_pct, brand.handling_rules),
        )
    for product in products:
        conn.execute(
            """
            INSERT INTO products
                (sku, threepl_id, brand_id, description, unit_cost_cents, case_qty, home_location)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                product.sku,
                threepl_id,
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
                threepl_id,
                product.brand_id,
                product.starting_on_hand,
            ),
        )
    for card in rate_cards:
        conn.execute(
            """
            INSERT INTO rate_cards (brand_id, threepl_id, receiving_per_unit_cents,
                                    storage_per_pallet_week_cents, pick_per_order_cents,
                                    pick_per_extra_unit_cents, bill_damaged_receiving,
                                    free_pallets)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                card.brand_id,
                threepl_id,
                card.receiving_per_unit_cents,
                card.storage_per_pallet_week_cents,
                card.pick_per_order_cents,
                card.pick_per_extra_unit_cents,
                card.bill_damaged_receiving,
                card.free_pallets,
            ),
        )
