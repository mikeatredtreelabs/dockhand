"""A read-only summary of the simulated warehouse: what is going on, per brand.

`warehouse_status` returns plain data (dataclasses); `format_status` turns it into a table
for the command line. Keeping the two apart means tests, and later an API, can use the data
without parsing printed text.

All SQL here is constant: no value from outside ever reaches a query.
"""

from dataclasses import dataclass
from datetime import datetime

import psycopg

from dockhand.warehouse import catalog


@dataclass(frozen=True)
class BrandStatus:
    brand_id: str
    brand_name: str
    asns_in_transit: int
    open_orders: int
    open_exceptions: int
    open_short_value_cents: int


@dataclass(frozen=True)
class WarehouseStatus:
    sim_time: datetime
    brands: list[BrandStatus]


# Each count is its own subquery, so one count never multiplies another (joining ASNs,
# orders and exceptions together would). The short value adds up the short_value_cents
# stored on each line of an exception's details.
_BRANDS_SQL = """
SELECT
    b.id,
    b.name,
    (SELECT count(*) FROM asns a
      WHERE a.brand_id = b.id AND a.status = 'in_transit'),
    (SELECT count(*) FROM orders o
      WHERE o.brand_id = b.id AND o.status = 'open'),
    (SELECT count(*) FROM exceptions e
      WHERE e.brand_id = b.id AND e.status = 'open'),
    (SELECT COALESCE(sum((line ->> 'short_value_cents')::BIGINT), 0)
       FROM exceptions e, jsonb_array_elements(e.details) AS line
      WHERE e.brand_id = b.id AND e.status = 'open')
FROM brands b
WHERE b.threepl_id = %s
ORDER BY b.id
"""


def warehouse_status(conn: psycopg.Connection) -> WarehouseStatus:
    """Read the simulated time and, for every brand in the catalog, its open activity."""
    clock = conn.execute("SELECT sim_time FROM simulator_clock WHERE id = 1").fetchone()
    if clock is None:
        raise RuntimeError("The warehouse has no clock yet. Run it with --reset first.")
    rows = conn.execute(_BRANDS_SQL, (catalog.THREEPL_ID,)).fetchall()
    brands = [
        BrandStatus(
            brand_id=row[0],
            brand_name=row[1],
            asns_in_transit=row[2],
            open_orders=row[3],
            open_exceptions=row[4],
            open_short_value_cents=int(row[5]),
        )
        for row in rows
    ]
    return WarehouseStatus(sim_time=clock[0], brands=brands)


def format_status(status: WarehouseStatus) -> str:
    """Lay the status out as a plain-text table."""
    headers = ["Brand", "ASNs in transit", "Open orders", "Open exceptions", "Open short value"]
    rows = [
        [
            b.brand_name,
            str(b.asns_in_transit),
            str(b.open_orders),
            str(b.open_exceptions),
            f"${b.open_short_value_cents / 100:,.2f}",
        ]
        for b in status.brands
    ]
    widths = [max(len(line[i]) for line in [headers, *rows]) for i in range(len(headers))]

    def render(cells: list[str]) -> str:
        # brand name left-aligned, numbers right-aligned
        parts = [cells[0].ljust(widths[0])]
        parts += [cell.rjust(width) for cell, width in zip(cells[1:], widths[1:], strict=True)]
        return "  ".join(parts)

    lines = [f"Simulated time: {status.sim_time:%Y-%m-%d %H:%M} UTC", ""]
    lines.append(render(headers))
    lines.append("  ".join("-" * width for width in widths))
    lines.extend(render(row) for row in rows)
    return "\n".join(lines)
