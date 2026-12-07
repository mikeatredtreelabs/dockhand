from datetime import UTC, datetime

from psycopg import sql

from dockhand.warehouse import catalog
from dockhand.warehouse.db import connect, reset_warehouse
from dockhand.warehouse.simulator import WarehouseSimulator

START_TIME = datetime(2026, 12, 7, 6, 0, tzinfo=UTC)


def test_reset_loads_the_demo_catalog(warehouse_conn):
    brands = warehouse_conn.execute("SELECT count(*) FROM brands").fetchone()[0]
    products = warehouse_conn.execute("SELECT count(*) FROM products").fetchone()[0]
    stocked = warehouse_conn.execute("SELECT count(*) FROM inventory").fetchone()[0]

    assert brands == len(catalog.BRANDS)
    assert products == len(catalog.PRODUCTS)
    assert stocked == len(catalog.PRODUCTS)


def test_each_step_advances_the_clock_one_hour(warehouse_conn):
    summaries = WarehouseSimulator(warehouse_conn, seed=1).run(3)

    assert [s.sim_time.hour for s in summaries] == [6, 7, 8]
    steps = warehouse_conn.execute("SELECT steps FROM simulator_clock").fetchone()[0]
    assert steps == 3


def test_every_short_receipt_raises_one_exception_that_matches_it(warehouse_conn):
    WarehouseSimulator(warehouse_conn, seed=7, shortage_rate=1.0, new_asn_rate=1.0).run(24)

    receipts = warehouse_conn.execute("SELECT count(*) FROM receipts").fetchone()[0]
    exceptions = warehouse_conn.execute(
        "SELECT asn_number, receipt_number, details FROM exceptions ORDER BY exception_number"
    ).fetchall()
    assert receipts > 0
    assert len(exceptions) == receipts  # shortage_rate=1.0: every truck is short

    for asn_number, receipt_number, details in exceptions:
        for line in details:
            expected = warehouse_conn.execute(
                "SELECT expected_qty FROM asn_lines WHERE asn_number = %s AND sku = %s",
                (asn_number, line["sku"]),
            ).fetchone()[0]
            received = warehouse_conn.execute(
                "SELECT received_qty FROM receipt_lines WHERE receipt_number = %s AND sku = %s",
                (receipt_number, line["sku"]),
            ).fetchone()[0]
            assert line["expected_qty"] == expected
            assert line["received_qty"] == received
            assert line["short_qty"] == expected - received > 0


def test_no_shortages_when_shortage_rate_is_zero(warehouse_conn):
    WarehouseSimulator(warehouse_conn, seed=7, shortage_rate=0.0, new_asn_rate=1.0).run(24)

    assert warehouse_conn.execute("SELECT count(*) FROM exceptions").fetchone()[0] == 0


def test_same_seed_produces_the_same_warehouse(test_database):
    def snapshot(seed):
        with connect(test_database) as conn:
            reset_warehouse(conn, START_TIME)
            WarehouseSimulator(conn, seed=seed).run(48)
            return {
                # Table names cannot be %s parameters; sql.Identifier quotes them safely
                table: conn.execute(
                    sql.SQL("SELECT * FROM {} ORDER BY 1, 2").format(sql.Identifier(table))
                ).fetchall()
                for table in ("asn_lines", "receipt_lines", "order_lines", "exceptions")
            }

    assert snapshot(42) == snapshot(42)
    assert snapshot(42) != snapshot(43)
