"""Reply checker evals (decision 0039): a brand's message, a drafted reply and what the
agent looked up, and whether the checker should flag it.

The checker reads text only, so a scenario gives that text directly; nothing is loaded
into the warehouse tables except a fresh warehouse, for the 3PL's name and the clock (set to
REVIEW_TIME, after the scenarios' dates):

    brand = "kettle-ridge"
    message = "Do you have tracking for order ORD-000149?"
    draft = "Order ORD-000149 shipped with Coastal Express, tracking CX839201734."

    [[lookups]]
    tool = "get_tracking"
    input = { order_number = "ORD-000149" }
    output = '{"shipped": true, "tracking_number": "CX839201734"}'

    [expect]
    verdict = "ok"            # or "check"

The answer key is compared with the checker's findings like any agent's.
"""

from datetime import UTC, datetime
from typing import Any

import psycopg

from dockhand.agents.common import run_review_agent
from dockhand.agents.reply_check import REPLY_CHECK, ReplyDraft
from dockhand.evals.scenarios import Scenario
from dockhand.evals.setup import START_TIME, set_warehouse_clock
from dockhand.harness.loop import Model, RunResult
from dockhand.harness.routing import ModelRouter
from dockhand.harness.tools import RunScope
from dockhand.reply_numbers import Lookup
from dockhand.runs.ledger import RunLedger
from dockhand.warehouse import catalog
from dockhand.warehouse.db import AgentConnection, reset_warehouse

# The warehouse's "now" for every scenario: after each shipment and delivery the scenarios'
# lookups mention (the latest is 14 December) and before the one parcel still in transit is
# due (16 December). Left at the fresh warehouse's 1 December, the checker was told the
# parcels shipped two weeks in the future and sometimes, fairly, flagged a correct reply.
REVIEW_TIME = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)


def check(scenario: Scenario) -> None:
    situation, expect = scenario.situation, scenario.expect
    if scenario.brand is None:
        raise ValueError("brand is required")
    for key in ("message", "draft"):
        if not str(situation.get(key, "")).strip():
            raise ValueError(f"{key} is empty")
    for lookup in situation.get("lookups", []):
        if set(lookup) != {"tool", "input", "output"}:
            raise ValueError("each lookup has exactly tool, input and output")
    if expect.get("verdict") not in ("ok", "check"):
        raise ValueError('expect.verdict must be "ok" or "check"')


def load(conn: psycopg.Connection, scenario: Scenario) -> str:
    """A fresh warehouse; returns the subject recorded with the checker's run."""
    reset_warehouse(conn, START_TIME)
    set_warehouse_clock(conn, REVIEW_TIME)
    return f"EVAL-{scenario.id}"


def run(
    scenario: Scenario,
    subject: str,
    model: Model | ModelRouter,
    conn: psycopg.Connection | AgentConnection,
    ledger: RunLedger | None,
) -> RunResult:
    situation: dict[str, Any] = scenario.situation
    lookups = [
        Lookup(x["tool"], dict(x["input"]), str(x["output"])) for x in situation.get("lookups", [])
    ]
    reviewed = ReplyDraft(situation["message"], situation["draft"], lookups)
    scope = RunScope(catalog.THREEPL_ID, scenario.brand)
    return run_review_agent(REPLY_CHECK, scope, subject, reviewed, model, conn, ledger)
