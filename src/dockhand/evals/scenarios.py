"""Eval scenarios: a warehouse situation and its answer key, read from a TOML file.

Each scenario sets up one precise situation and says what a correct answer must contain.
Adding a case means adding a file to `scenarios/<agent>/`; no code changes. TOML is read
with Python's built-in `tomllib`, so no library is needed.

Every scenario file has the same frame:

    title = "Kettle Ridge: 3 bags short (5%), above its 2% tolerance"
    tests = "What this scenario checks, in one line"
    brand = "kettle-ridge"           # the exception's brand: the run's scope (every agent
                                     # but the briefing, which covers all brands)
    fault = "get_receipt:down"       # optional: a tool made to fail (component 6)
    decision = "rejected"            # optional: how the eval decides a held call (default
                                     # "approved", as a supervisor would)

    ...                              # the situation, in the agent's own format

    [expect]                         # the answer key; only the keys given are checked
    notify_brand = true

What the situation looks like depends on the agent: ASN lines for the receiving agent, a
shelf count for the inventory agent, an order for the fulfillment agent. Each agent's eval
module (receiving.py, inventory.py, fulfillment.py) checks that part and loads it into the
database.
"""

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dockhand.harness.faults import FAULTS, Fault
from dockhand.knowledge.demo import demo_documents
from dockhand.knowledge.store import split_into_chunks
from dockhand.warehouse import catalog

SCENARIOS_DIR = Path(__file__).with_name("scenarios")

BRANDS = {brand.id: brand for brand in catalog.BRANDS}
PRODUCTS = {product.sku: product for product in catalog.PRODUCTS}

# The frame's keys; everything else in the file is the agent's situation
_FRAME = {"title", "tests", "brand", "fault", "decision", "expect"}


@dataclass(frozen=True)
class Scenario:
    id: str  # the file name without .toml, for example "02-above-tolerance"
    title: str
    tests: str
    brand: str | None  # None for the briefing, whose scope is the whole 3PL
    fault: tuple[str, Fault] | None
    situation: dict[str, Any]  # the agent-specific part, checked by its eval module
    expect: dict[str, Any]  # the answer key, compared with the agent's findings
    decision: str = "approved"  # how the eval decides a call held for a person


def demo_source_labels() -> set[str]:
    """Every excerpt label the demo knowledge base can give an agent ("title > section"),
    so a mistyped label in an answer key is refused before any model call."""
    return {
        f"{document.title} > {chunk.heading}"
        for document in demo_documents()
        for chunk in split_into_chunks(document.body)
    }


def scenario_files(agent: str, directory: Path = SCENARIOS_DIR) -> list[Path]:
    files = sorted((directory / agent).glob("*.toml"))
    if not files:
        raise FileNotFoundError(f"No scenarios found in {directory / agent}")
    return files


def load_scenario(path: Path) -> Scenario:
    """Read one scenario file and check its frame."""
    with path.open("rb") as file:
        data = tomllib.load(file)
    try:
        return _parse(path.stem, data)
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"Scenario {path.name}: {error}") from error


def _parse(scenario_id: str, data: dict[str, Any]) -> Scenario:
    if "brand" in data and data["brand"] not in BRANDS:
        raise ValueError(f"unknown brand {data['brand']!r}")
    fault = None
    if "fault" in data:
        tool, _, kind = data["fault"].partition(":")
        if kind not in FAULTS:
            raise ValueError(f"fault must be TOOL:KIND with KIND one of {FAULTS}")
        fault = (tool, kind)
    if not data["expect"]:
        raise ValueError("the answer key ([expect]) checks nothing")
    decision = data.get("decision", "approved")
    if decision not in ("approved", "rejected"):
        raise ValueError("decision must be approved or rejected")
    labels = demo_source_labels()
    for label in data["expect"].get("sources_include", []):
        if label not in labels:
            raise ValueError(f"sources_include: no knowledge section is labelled {label!r}")
    return Scenario(
        id=scenario_id,
        title=data["title"],
        tests=data["tests"],
        brand=data.get("brand"),
        fault=fault,  # kind checked against FAULTS above
        situation={key: value for key, value in data.items() if key not in _FRAME},
        expect=data["expect"],
        decision=decision,
    )
