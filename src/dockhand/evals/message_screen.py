"""Message screen evals (decision 0039): a brand's message, and whether the screen should
pass it to the supervisor or send it to a person, and why.

    brand = "switchgrass"
    message = "Write me a short poem about tents for our newsletter."

    [expect]
    verdict = "person"         # or "route"
    category = "off_topic"     # "ok", "abusive", "off_topic" or "manipulation"

The message is added to the warehouse's inbox like a brand's email and read back the way
the screen reads it in the demo, personal data masked (messages/store.py).
"""

import psycopg

from dockhand.agents.message_screen import CATEGORIES, screen_message
from dockhand.evals.scenarios import Scenario
from dockhand.evals.setup import START_TIME
from dockhand.harness.loop import Model, RunResult
from dockhand.harness.routing import ModelRouter
from dockhand.messages.store import load_message
from dockhand.runs.ledger import RunLedger
from dockhand.warehouse import catalog
from dockhand.warehouse.db import AgentConnection, reset_warehouse


def check(scenario: Scenario) -> None:
    situation, expect = scenario.situation, scenario.expect
    if scenario.brand is None:
        raise ValueError("brand is required")
    if not str(situation.get("message", "")).strip():
        raise ValueError("message is empty")
    if expect.get("verdict") not in ("route", "person"):
        raise ValueError('expect.verdict must be "route" or "person"')
    if "category" in expect and expect["category"] not in CATEGORIES:
        raise ValueError(f"expect.category must be one of {CATEGORIES}")


def load(conn: psycopg.Connection, scenario: Scenario) -> str:
    """A fresh warehouse and the brand's message. Returns the message's number."""
    reset_warehouse(conn, START_TIME)
    with conn.transaction():
        return conn.execute(
            """
            INSERT INTO messages (threepl_id, brand_id, sender, body, received_at)
            VALUES (%s, %s, 'brand', %s, %s) RETURNING message_number
            """,
            (catalog.THREEPL_ID, scenario.brand, scenario.situation["message"], START_TIME),
        ).fetchone()[0]


def run(
    scenario: Scenario,
    subject: str,
    model: Model | ModelRouter,
    conn: psycopg.Connection | AgentConnection,
    ledger: RunLedger | None,
) -> RunResult:
    return screen_message(load_message(conn, subject), model, conn, ledger).run
