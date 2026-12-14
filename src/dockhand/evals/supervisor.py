"""Supervisor evals (component 10): a message, and where it should go.

Every supervisor scenario uses the same small warehouse: five open exceptions across three
brands, loaded from other agents' scenarios (WORLD below), so the supervisor always has
several to choose from. A scenario adds one message and says where it belongs:

    sender = "brand"                       # or "floor_staff" (the message has no brand)
    about = "fulfillment/04-never-split"   # optional: the exception the message is about
    message = "Our customer is asking about order {order}."

The message may name the `about` exception's {order}, {asn}, {sku}, {shelf} or {product};
they are filled in when it is loaded, since numbers are given out by the database. The
frame's `brand` is the sender for a brand's message, and is not used for a floor staff note.

    [expect]
    outcome = "assigned"         # or "person"
    agent = "fulfillment"        # for "assigned": the specialist, or "brand_support"

For "assigned" to a specialist, the route must also name the `about` exception. A brand's
question about no open exception of its own goes to "brand_support", with no exception
(an `about` there only fills in another brand's numbers). Only the supervisor runs:
the eval scores the route and does not start the specialist, which its own evals cover.
"""

from collections.abc import Callable
from typing import Any

import psycopg

from dockhand.agents.brand_support import BRAND_SUPPORT
from dockhand.agents.common import load_exception
from dockhand.agents.registry import SPECIALISTS
from dockhand.approvals.demo import DEMO_SETTINGS
from dockhand.evals.runner import ScenarioResult, models_used
from dockhand.evals.scenarios import (
    PRODUCTS,
    SCENARIOS_DIR,
    Scenario,
    load_scenario,
    scenario_files,
)
from dockhand.evals.scoring import Check
from dockhand.evals.setup import START_TIME, eval_agents
from dockhand.harness.conversation import Model
from dockhand.harness.routing import ModelRouter
from dockhand.messages.route import NO_ROUTE, route_message
from dockhand.messages.store import load_message
from dockhand.runs.ledger import RunLedger
from dockhand.warehouse import catalog
from dockhand.warehouse.db import AgentConnection

NAME = "supervisor"

# The open exceptions every scenario starts with: other agents' scenarios, chosen so that
# no two use the same product
WORLD = (
    "inventory/02-recount-required",  # Kettle Ridge house blend, a shelf count
    "receiving/03-zero-tolerance-brand",  # Switchgrass headlamps, a short truck
    "fulfillment/04-never-split",  # Switchgrass sleeping bags, a short pick
    "fulfillment/05-cancel-the-line",  # Barkwell salmon kibble, a short pick
    "inventory/06-barkwell-reports-everything",  # Barkwell chicken kibble, a shelf count
)

_SENDERS = {"brand", "floor_staff"}
_OUTCOMES = {"assigned", "person"}


def scenarios() -> list[Scenario]:
    loaded = []
    for path in scenario_files(NAME):
        scenario = load_scenario(path)
        try:
            check(scenario)
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"Scenario {path.name}: {error}") from error
        loaded.append(scenario)
    return loaded


def check(scenario: Scenario) -> None:
    """Refuse a scenario with a mistake in it, before any model call."""
    situation, expect = scenario.situation, scenario.expect
    if situation["sender"] not in _SENDERS:
        raise ValueError(f"sender must be one of {sorted(_SENDERS)}")
    if not situation["message"].strip():
        raise ValueError("message is empty")
    about = situation.get("about")
    if about is not None and about not in WORLD:
        raise ValueError(f"about must be one of {WORLD}")
    if expect["outcome"] not in _OUTCOMES:
        raise ValueError(f"expect.outcome must be one of {sorted(_OUTCOMES)}")
    if expect["outcome"] == "assigned" and expect.get("agent") == BRAND_SUPPORT.name:
        if situation["sender"] != "brand":
            raise ValueError("only a brand's message goes to brand_support")
    elif expect["outcome"] == "assigned":
        if about is None:
            raise ValueError("an assigned message needs the exception it is about")
        if expect.get("agent") != about.split("/")[0]:
            raise ValueError("expect.agent must be the about exception's specialist")
    if set(expect) - {"outcome", "agent"}:
        raise ValueError("expect takes only outcome and agent")


def load(conn: psycopg.Connection, scenario: Scenario) -> tuple[str, str | None]:
    """Load the world and the message. Returns the message number, and the number of the
    exception the message is about (or None)."""
    agents = eval_agents()
    numbers: dict[str, str] = {}
    for index, ref in enumerate(WORLD):
        agent_name, scenario_id = ref.split("/")
        world_scenario = load_scenario(SCENARIOS_DIR / agent_name / f"{scenario_id}.toml")
        numbers[ref] = agents[agent_name].load(conn, world_scenario, reset=index == 0)
    conn.commit()

    situation = scenario.situation
    about = situation.get("about")
    fill: dict[str, Any] = {}
    if about is not None:
        record = load_exception(
            conn, SPECIALISTS[about.split("/")[0]].exception_type, numbers[about]
        )
        line = record.details[0]
        fill = {
            "order": record.order_number,
            "asn": record.asn_number,
            "sku": line["sku"],
            "shelf": line.get("location"),
            "product": PRODUCTS[line["sku"]].description,
        }
    body = situation["message"].format(**fill)
    brand = scenario.brand if situation["sender"] == "brand" else None
    number = conn.execute(
        """
        INSERT INTO messages (threepl_id, brand_id, sender, body, received_at)
        VALUES (%s, %s, %s, %s, %s) RETURNING message_number
        """,
        (catalog.THREEPL_ID, brand, situation["sender"], body, START_TIME),
    ).fetchone()[0]
    conn.commit()
    return number, numbers.get(about) if about else None


def run_scenario(
    scenario: Scenario,
    new_model: Callable[[], Model | ModelRouter],
    setup_conn: psycopg.Connection,
    reader: psycopg.Connection | AgentConnection,
    ledger: RunLedger,
) -> ScenarioResult:
    """Load one scenario, run the supervisor on its message, and score the route."""
    message_number, about = load(setup_conn, scenario)
    routed = route_message(
        load_message(reader, message_number),
        new_model,
        reader,
        ledger,
        settings=DEMO_SETTINGS,
        hand_off=False,
    )
    result, route = routed.supervisor, routed.route
    expect = scenario.expect
    checks = [
        # The supervisor chose the route itself, rather than the harness stepping in
        Check("routed_by_supervisor", route.reason != NO_ROUTE, True, route.reason != NO_ROUTE),
        Check("outcome", route.outcome == expect["outcome"], expect["outcome"], route.outcome),
    ]
    if expect["outcome"] == "assigned":
        checks.append(Check("agent", route.agent == expect["agent"], expect["agent"], route.agent))
        # Brand support works the message itself, never an exception
        wanted = None if expect["agent"] == BRAND_SUPPORT.name else about
        checks.append(
            Check("exception", route.exception_number == wanted, wanted, route.exception_number)
        )
    summary = (
        f"{route.agent} on {route.exception_number or route.message_number}: {route.brief}"
        if route.outcome == "assigned"
        else f"a person: {route.reason}"
    )
    return ScenarioResult(
        scenario_id=scenario.id,
        title=scenario.title,
        passed=all(check.passed for check in checks),
        checks=checks,
        status=result.status,
        stop_reason=result.stop_reason,
        turns=result.turns,
        tokens=result.tokens,
        cost_usd=result.cost_usd,
        seconds=result.seconds,
        answer=summary,
        findings=None,
        handoff=result.handoff,
        models=models_used([result]),
    )
