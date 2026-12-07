"""Compare what an ASN promised with what a receipt counted.

This is the check a real warehouse system runs after a truck is unloaded. It is kept as a
pure function (no database) so it is easy to test and to explain.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Shortage:
    sku: str
    expected_qty: int
    received_qty: int
    unit_cost_cents: int

    @property
    def short_qty(self) -> int:
        return self.expected_qty - self.received_qty

    @property
    def short_value_cents(self) -> int:
        return self.short_qty * self.unit_cost_cents

    def as_dict(self) -> dict[str, int | str]:
        """The shape stored in an exception's details column."""
        return {
            "sku": self.sku,
            "expected_qty": self.expected_qty,
            "received_qty": self.received_qty,
            "short_qty": self.short_qty,
            "short_value_cents": self.short_value_cents,
        }


def find_shortages(
    expected: dict[str, int],
    received: dict[str, int],
    unit_costs: dict[str, int],
) -> list[Shortage]:
    """Return one Shortage for every SKU that arrived with fewer units than the ASN said.

    expected and received map SKU to quantity. A SKU missing from the receipt counts as
    zero received. Extra units (overages) are not shortages and are ignored here.
    """
    shortages = []
    for sku, expected_qty in sorted(expected.items()):
        received_qty = received.get(sku, 0)
        if received_qty < expected_qty:
            shortages.append(Shortage(sku, expected_qty, received_qty, unit_costs[sku]))
    return shortages
