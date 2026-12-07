from conftest import START_TIME

from dockhand.warehouse import catalog
from dockhand.warehouse.simulator import WarehouseSimulator
from dockhand.warehouse.status import format_status, warehouse_status


def test_fresh_warehouse_reports_zero_activity_for_every_brand(warehouse_conn):
    status = warehouse_status(warehouse_conn)

    assert status.sim_time == START_TIME
    assert len(status.brands) == len(catalog.BRANDS) == 3
    for brand in status.brands:
        assert brand.asns_in_transit == 0
        assert brand.open_orders == 0
        assert brand.open_exceptions == 0
        assert brand.open_short_value_cents == 0


def test_status_matches_the_exceptions_table_after_shortages(warehouse_conn):
    WarehouseSimulator(warehouse_conn, seed=7, shortage_rate=1.0, new_asn_rate=1.0).run(24)

    status = warehouse_status(warehouse_conn)

    assert sum(b.open_exceptions for b in status.brands) > 0
    for brand in status.brands:
        count, value = warehouse_conn.execute(
            """
            SELECT count(*),
                   COALESCE(sum((SELECT sum((line ->> 'short_value_cents')::BIGINT)
                                   FROM jsonb_array_elements(details) AS line)), 0)
              FROM exceptions WHERE brand_id = %s AND status = 'open'
            """,
            (brand.brand_id,),
        ).fetchone()
        assert brand.open_exceptions == count
        assert brand.open_short_value_cents == value
        assert brand.open_short_value_cents > 0 or count == 0
    assert "$" in format_status(status)
