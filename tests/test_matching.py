from dockhand.warehouse.matching import find_shortages

COSTS = {"A": 100, "B": 250}


def test_matching_receipt_has_no_shortages():
    assert find_shortages({"A": 10, "B": 5}, {"A": 10, "B": 5}, COSTS) == []


def test_short_line_is_reported_with_quantity_and_value():
    shortages = find_shortages({"A": 10, "B": 5}, {"A": 7, "B": 5}, COSTS)

    assert len(shortages) == 1
    assert shortages[0].sku == "A"
    assert shortages[0].short_qty == 3
    assert shortages[0].short_value_cents == 300


def test_sku_missing_from_receipt_counts_as_zero_received():
    shortages = find_shortages({"A": 10, "B": 4}, {"A": 10}, COSTS)

    assert [(s.sku, s.short_qty, s.short_value_cents) for s in shortages] == [("B", 4, 1000)]


def test_overage_is_not_a_shortage():
    assert find_shortages({"A": 10}, {"A": 12}, COSTS) == []
