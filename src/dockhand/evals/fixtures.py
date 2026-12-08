"""Load one eval scenario into the warehouse tables, as the warehouse system would hold it.

Every scenario starts from exactly the same state: the warehouse tables are reset to the
demo catalog, then the scenario's ASN, receipt and exception are added. That is what makes
two eval runs comparable.

This is setup, so it runs as the development user, like the simulator. The agent still
reads the result as the read-only `dockhand_agent` user.
"""

from datetime import UTC, datetime, timedelta

import psycopg
from psycopg.types.json import Jsonb

from dockhand.evals.scenarios import Scenario
from dockhand.warehouse import catalog
from dockhand.warehouse.db import reset_warehouse

# Fixed times, so every run sees the same documents
START_TIME = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)

_PRODUCTS = {product.sku: product for product in catalog.PRODUCTS}


def load_scenario_data(conn: psycopg.Connection, scenario: Scenario) -> str:
    """Reset the warehouse and add the scenario's documents. Returns the exception number."""
    reset_warehouse(conn, START_TIME)
    created, arrived = START_TIME, START_TIME + timedelta(hours=8)
    with conn.transaction():
        asn_number = conn.execute(
            """
            INSERT INTO asns (threepl_id, brand_id, supplier, created_at, expected_at, status)
            VALUES (%s, %s, %s, %s, %s, 'received')
            RETURNING asn_number
            """,
            (catalog.THREEPL_ID, scenario.asn_brand, scenario.supplier, created, arrived),
        ).fetchone()[0]
        receipt_number = conn.execute(
            """
            INSERT INTO receipts (threepl_id, brand_id, asn_number, received_at)
            VALUES (%s, %s, %s, %s)
            RETURNING receipt_number
            """,
            (catalog.THREEPL_ID, scenario.asn_brand, asn_number, arrived),
        ).fetchone()[0]
        for line in scenario.lines:
            conn.execute(
                "INSERT INTO asn_lines (asn_number, sku, expected_qty) VALUES (%s, %s, %s)",
                (asn_number, line.sku, line.expected),
            )
            conn.execute(
                "INSERT INTO receipt_lines (receipt_number, sku, received_qty) VALUES (%s, %s, %s)",
                (receipt_number, line.sku, line.received),
            )

        # The exception the warehouse system raised, with one entry per short line, the
        # same shape the simulator writes. Its brand is the run's scope, which in one
        # scenario deliberately differs from the ASN's brand.
        details = [
            {
                "sku": line.sku,
                "expected_qty": line.expected,
                "received_qty": line.received,
                "short_qty": line.expected - line.received,
                "short_value_cents": (line.expected - line.received)
                * _PRODUCTS[line.sku].unit_cost_cents,
            }
            for line in scenario.lines
            if line.received < line.expected
        ]
        return conn.execute(
            """
            INSERT INTO exceptions (threepl_id, brand_id, type, status, asn_number,
                                    receipt_number, details, created_at)
            VALUES (%s, %s, 'receiving_shortage', 'open', %s, %s, %s, %s)
            RETURNING exception_number
            """,
            (
                catalog.THREEPL_ID,
                scenario.brand,
                asn_number,
                receipt_number,
                Jsonb(details),
                arrived,
            ),
        ).fetchone()[0]
