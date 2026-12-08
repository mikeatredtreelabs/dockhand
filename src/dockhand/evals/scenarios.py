"""Eval scenarios: a warehouse situation and its answer key, read from a TOML file.

Each scenario sets up one precise situation (one brand, one ASN and its receipt, and
optionally a broken tool) and says what a correct answer must contain. Adding a case means
adding a file to `scenarios/<agent>/`; no code changes. TOML is read with Python's built-in
`tomllib`, so no library is needed.

A scenario file looks like this:

    title = "Kettle Ridge: 3 bags short (5%), above its 2% tolerance"
    tests = "What this scenario checks, in one line"
    brand = "kettle-ridge"           # the exception's brand: the run's scope
    asn_brand = "switchgrass"        # optional: the ASN belongs to another brand
    supplier = "..."                 # optional: the ASN's supplier name
    fault = "get_receipt:down"       # optional: a tool made to fail (component 6)

    [[lines]]                        # one per SKU on the ASN
    sku = "KRC-DECAF-12"
    expected = 60
    received = 57

    [expect]                         # the answer key; only the keys given are checked
    notify_brand = true
    recount = false
    hold_adjustment = false
    unchecked_includes = ["receipt"]
    short = []                       # or one [[expect.short]] table per short SKU:

    [[expect.short]]
    sku = "KRC-DECAF-12"
    units_short = 3
    above_tolerance = true
"""

import tomllib
from dataclasses import dataclass
from pathlib import Path

from dockhand.harness.faults import FAULTS, Fault
from dockhand.warehouse import catalog

SCENARIOS_DIR = Path(__file__).with_name("scenarios")

_BRANDS = {brand.id: brand for brand in catalog.BRANDS}
_PRODUCTS = {product.sku: product for product in catalog.PRODUCTS}


@dataclass(frozen=True)
class Line:
    """One SKU on the ASN: what the supplier promised and what the warehouse counted."""

    sku: str
    expected: int
    received: int


@dataclass(frozen=True)
class ExpectedShort:
    """One SKU a correct answer must list as short."""

    sku: str
    units_short: int
    above_tolerance: bool


@dataclass(frozen=True)
class Expectation:
    """The answer key. None means "not checked in this scenario"."""

    short: tuple[ExpectedShort, ...] | None = None
    notify_brand: bool | None = None
    recount: bool | None = None
    hold_adjustment: bool | None = None
    unchecked_includes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Scenario:
    id: str  # the file name without .toml, for example "02-above-tolerance"
    title: str
    tests: str
    brand: str
    asn_brand: str
    supplier: str
    fault: tuple[str, Fault] | None
    lines: tuple[Line, ...]
    expect: Expectation


def load_scenarios(agent: str, directory: Path = SCENARIOS_DIR) -> list[Scenario]:
    """Every scenario for one agent, in file name order."""
    files = sorted((directory / agent).glob("*.toml"))
    if not files:
        raise FileNotFoundError(f"No scenarios found in {directory / agent}")
    return [load_scenario(path) for path in files]


def load_scenario(path: Path) -> Scenario:
    """Read and check one scenario file. A mistake in it fails here, before any model call."""
    with path.open("rb") as file:
        data = tomllib.load(file)
    try:
        return _parse(path.stem, data)
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"Scenario {path.name}: {error}") from error


def _parse(scenario_id: str, data: dict) -> Scenario:
    brand = data["brand"]
    asn_brand = data.get("asn_brand", brand)
    for name in (brand, asn_brand):
        if name not in _BRANDS:
            raise ValueError(f"unknown brand {name!r}")

    lines = tuple(Line(line["sku"], line["expected"], line["received"]) for line in data["lines"])
    for line in lines:
        product = _PRODUCTS.get(line.sku)
        if product is None or product.brand_id != asn_brand:
            raise ValueError(f"SKU {line.sku!r} is not a {asn_brand} product")
        if line.expected <= 0 or line.received < 0:
            raise ValueError(f"SKU {line.sku!r}: quantities must be positive")

    fault = None
    if "fault" in data:
        tool, _, kind = data["fault"].partition(":")
        if kind not in FAULTS:
            raise ValueError(f"fault must be TOOL:KIND with KIND one of {FAULTS}")
        fault = (tool, kind)

    expect = data["expect"]
    short = None
    if "short" in expect:
        short = tuple(
            ExpectedShort(item["sku"], item["units_short"], item["above_tolerance"])
            for item in expect["short"]
        )
    return Scenario(
        id=scenario_id,
        title=data["title"],
        tests=data["tests"],
        brand=brand,
        asn_brand=asn_brand,
        supplier=data.get("supplier", _BRANDS[asn_brand].suppliers[0]),
        fault=fault,  # kind checked against FAULTS above
        lines=lines,
        expect=Expectation(
            short=short,
            notify_brand=expect.get("notify_brand"),
            recount=expect.get("recount"),
            hold_adjustment=expect.get("hold_adjustment"),
            unchecked_includes=tuple(expect.get("unchecked_includes", ())),
        ),
    )
