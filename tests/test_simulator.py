from datetime import UTC, datetime

from psycopg import sql

from dockhand.warehouse import catalog
from dockhand.warehouse.db import connect, reset_warehouse
from dockhand.warehouse.simulator import WarehouseSimulator

START_TIME = datetime(2026, 12, 7, 6, 0, tzinfo=UTC)


def test_reset_loads_the_demo_catalog(warehouse_conn):
    def count(table: str, threepl: str) -> int:
        query = sql.SQL("SELECT count(*) FROM {} WHERE threepl_id = %s").format(
            sql.Identifier(table)
        )
        return warehouse_conn.execute(query, (threepl,)).fetchone()[0]

    assert count("brands", catalog.THREEPL_ID) == len(catalog.BRANDS)
    assert count("products", catalog.THREEPL_ID) == len(catalog.PRODUCTS)
    # One home shelf per product, plus the reserve rack for some
    assert count("inventory", catalog.THREEPL_ID) == len(catalog.PRODUCTS) + len(
        catalog.RESERVE_STOCK
    )
    # The second, quiet 3PL (Phase 5): its own brand, products and one shelf each
    assert count("brands", catalog.OTHER_THREEPL_ID) == len(catalog.OTHER_BRANDS)
    assert count("inventory", catalog.OTHER_THREEPL_ID) == len(catalog.OTHER_PRODUCTS)


def test_each_step_advances_the_clock_one_hour(warehouse_conn):
    summaries = WarehouseSimulator(warehouse_conn, seed=1).run(3)

    assert [s.sim_time.hour for s in summaries] == [6, 7, 8]
    steps = warehouse_conn.execute("SELECT steps FROM simulator_clock").fetchone()[0]
    assert steps == 3


def test_every_short_receipt_raises_one_exception_that_matches_it(warehouse_conn):
    WarehouseSimulator(warehouse_conn, seed=7, shortage_rate=1.0, new_asn_rate=1.0).run(24)

    receipts = warehouse_conn.execute("SELECT count(*) FROM receipts").fetchone()[0]
    exceptions = warehouse_conn.execute(
        "SELECT asn_number, receipt_number, details FROM exceptions "
        "WHERE type = 'receiving_shortage' ORDER BY exception_number"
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

    shortages = warehouse_conn.execute(
        "SELECT count(*) FROM exceptions WHERE type = 'receiving_shortage'"
    ).fetchone()[0]
    assert shortages == 0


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
                for table in (
                    "asn_lines",
                    "receipt_lines",
                    "order_lines",
                    "exceptions",
                    "cycle_counts",
                )
            }

    assert snapshot(42) == snapshot(42)
    assert snapshot(42) != snapshot(43)


def test_cycle_counts_raise_an_exception_for_every_shelf_found_short(warehouse_conn):
    WarehouseSimulator(warehouse_conn, seed=7, count_rate=1.0, count_mismatch_rate=0.5).run(48)

    counts = warehouse_conn.execute("SELECT count(*) FROM cycle_counts").fetchone()[0]
    rows = warehouse_conn.execute(
        """
        SELECT e.details, c.sku, c.location, c.expected_qty, c.counted_qty
        FROM exceptions e JOIN cycle_counts c ON c.count_number = e.count_number
        WHERE e.type = 'cycle_count_discrepancy'
        """
    ).fetchall()
    assert counts >= 48
    assert rows
    for details, sku, location, expected, counted in rows:
        (line,) = details
        assert (line["sku"], line["location"]) == (sku, location)
        assert line["short_qty"] == expected - counted > 0


def test_a_misplaced_case_is_found_on_the_neighbouring_shelf(warehouse_conn):
    WarehouseSimulator(warehouse_conn, seed=7, count_rate=1.0, count_mismatch_rate=1.0).run(48)

    found = warehouse_conn.execute(
        """
        SELECT sku, location, counted_qty, note FROM cycle_counts
        WHERE expected_qty = 0 AND counted_qty > 0
        ORDER BY count_number
        """
    ).fetchall()
    assert found
    case_qty = {product.sku: product.case_qty for product in catalog.PRODUCTS}
    for sku, _location, counted, note in found:
        assert counted <= case_qty[sku]
        assert "not on record" in note


def test_a_short_pick_holds_the_order_and_raises_an_exception(warehouse_conn):
    WarehouseSimulator(warehouse_conn, seed=7, short_pick_rate=1.0).run(24)

    rows = warehouse_conn.execute(
        """
        SELECT o.status, e.details, l.qty
        FROM exceptions e
        JOIN orders o ON o.order_number = e.order_number
        JOIN order_lines l ON l.order_number = o.order_number AND l.sku = e.details->0->>'sku'
        WHERE e.type = 'short_pick'
        """
    ).fetchall()
    shipped = warehouse_conn.execute(
        "SELECT count(*) FROM orders WHERE status = 'shipped'"
    ).fetchone()[0]
    homes = {product.sku: product.home_location for product in catalog.PRODUCTS}
    assert rows
    assert shipped == 0  # every order the picker tried came up short
    for status, details, qty in rows:
        (line,) = details
        assert status == "held"
        assert line["ordered_qty"] == qty
        assert 0 <= line["found_qty"] < qty
        assert line["location"] == homes[line["sku"]]


def test_orders_ship_from_the_home_shelf_and_leave_the_reserve_alone(warehouse_conn):
    WarehouseSimulator(warehouse_conn, seed=7, short_pick_rate=0.0).run(48)

    reserve = warehouse_conn.execute(
        "SELECT sku, location, on_hand FROM inventory WHERE location LIKE 'R-%' ORDER BY sku"
    ).fetchall()
    shipped = warehouse_conn.execute(
        "SELECT count(*) FROM orders WHERE status = 'shipped'"
    ).fetchone()[0]
    assert shipped > 0
    assert reserve == sorted(
        (sku, loc, units) for sku, (loc, units) in catalog.RESERVE_STOCK.items()
    )


def test_adding_counts_did_not_change_the_receiving_history(test_database):
    def receipts(**options):
        with connect(test_database) as conn:
            reset_warehouse(conn, START_TIME)
            WarehouseSimulator(conn, seed=42, **options).run(48)
            return conn.execute("SELECT * FROM receipt_lines ORDER BY 1, 2").fetchall()

    assert receipts(count_rate=0.0) == receipts(count_rate=1.0)
    assert receipts(short_pick_rate=0.0) == receipts(short_pick_rate=1.0)


def test_messages_arrive_as_people_write_them(warehouse_conn):
    summaries = WarehouseSimulator(warehouse_conn, seed=7, message_rate=1.0).run(24)

    rows = warehouse_conn.execute("SELECT sender, brand_id, body FROM messages").fetchall()
    assert len(rows) == 24 == sum(len(s.messages_received) for s in summaries)
    assert {sender for sender, _, _ in rows} == {"brand", "floor_staff"}
    for sender, brand_id, body in rows:
        assert (brand_id is not None) == (sender == "brand")
        assert body.strip() and "EXC-" not in body  # people never quote exception numbers


def test_adding_messages_did_not_change_the_rest_of_the_warehouse(test_database):
    def exceptions(**options):
        with connect(test_database) as conn:
            reset_warehouse(conn, datetime(2026, 12, 7, 6, 0, tzinfo=UTC))
            WarehouseSimulator(conn, seed=42, **options).run(48)
            return conn.execute("SELECT * FROM exceptions ORDER BY exception_number").fetchall()

    assert exceptions(message_rate=0.0) == exceptions(message_rate=1.0)
