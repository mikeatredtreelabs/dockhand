"""What every agent's evals share: the fixed start time, and how an agent plugs into evals.

Each agent with evals has an eval module (receiving.py, inventory.py, fulfillment.py,
damage.py, billing.py, brand_support.py, briefing.py, and the checkers reply_check.py and
message_screen.py, which also say how to run one) with two functions: `check` refuses a
scenario with a mistake in it, before any model call, and `load` puts the scenario into the
warehouse tables and returns what to work on: an exception's number, for brand support a
brand's message's, for the briefing the 3PL's id. Setup uses the development user, like the
simulator; the agent still reads as the read-only agent user.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import psycopg

from dockhand.agents.common import AgentDefinition
from dockhand.evals.scenarios import Scenario, load_scenario, scenario_files

# Fixed times, so every run sees the same documents
START_TIME = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)


def set_warehouse_clock(conn: psycopg.Connection, at: datetime) -> None:
    """Move the eval warehouse's clock to `at`: the "now" every agent is told when its run
    starts (agents/clock.py). Each scenario sets it just after its own events, so the
    agent judges deadlines by the scenario's dates, never by the day the evals are run."""
    with conn.transaction():  # committed at once, like the reset before it
        conn.execute("UPDATE simulator_clock SET sim_time = %s WHERE id = 1", (at,))


@dataclass(frozen=True)
class EvalAgent:
    """An agent, and how to set up its scenarios."""

    agent: AgentDefinition
    check: Callable[[Scenario], None]
    load: Callable[[psycopg.Connection, Scenario], str]
    # For agents that act: answer key entries checked in the database after the run, and
    # the function that checks them (Phase 3)
    outcome_keys: frozenset[str] = frozenset()
    outcome: Callable[[psycopg.Connection, str, Scenario], list] | None = None
    # For the checkers (works_on "review", decision 0039): how to run one on its scenario,
    # given the subject `load` returned, the model, the agent user and the ledger
    run: Callable[..., Any] | None = None

    def scenarios(self) -> list[Scenario]:
        """Every scenario for this agent, in file name order, each one checked."""
        loaded = []
        for path in scenario_files(self.agent.name):
            scenario = load_scenario(path)
            try:
                self.check(scenario)
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f"Scenario {path.name}: {error}") from error
            loaded.append(scenario)
        return loaded


def eval_agents() -> dict[str, EvalAgent]:
    """Every agent that has evals, by name."""
    # Imported here: the agent eval modules import START_TIME from this file
    from dockhand.agents.billing import BILLING
    from dockhand.agents.brand_support import BRAND_SUPPORT
    from dockhand.agents.briefing import BRIEFING
    from dockhand.agents.damage import DAMAGE
    from dockhand.agents.fulfillment import FULFILLMENT
    from dockhand.agents.inventory import INVENTORY
    from dockhand.agents.message_screen import MESSAGE_SCREEN
    from dockhand.agents.receiving import RECEIVING
    from dockhand.agents.reply_check import REPLY_CHECK
    from dockhand.evals import (
        billing,
        brand_support,
        briefing,
        damage,
        fulfillment,
        inventory,
        message_screen,
        receiving,
        reply_check,
    )

    return {
        "receiving": EvalAgent(RECEIVING, receiving.check, receiving.load),
        "inventory": EvalAgent(
            INVENTORY,
            inventory.check,
            inventory.load,
            inventory.OUTCOME_KEYS,
            inventory.outcome_checks,
        ),
        "fulfillment": EvalAgent(FULFILLMENT, fulfillment.check, fulfillment.load),
        "damage": EvalAgent(
            DAMAGE, damage.check, damage.load, damage.OUTCOME_KEYS, damage.outcome_checks
        ),
        "billing": EvalAgent(
            BILLING, billing.check, billing.load, billing.OUTCOME_KEYS, billing.outcome_checks
        ),
        "brand_support": EvalAgent(
            BRAND_SUPPORT,
            brand_support.check,
            brand_support.load,
            brand_support.OUTCOME_KEYS,
            brand_support.outcome_checks,
        ),
        "briefing": EvalAgent(BRIEFING, briefing.check, briefing.load),
        "reply_check": EvalAgent(
            REPLY_CHECK, reply_check.check, reply_check.load, run=reply_check.run
        ),
        "message_screen": EvalAgent(
            MESSAGE_SCREEN, message_screen.check, message_screen.load, run=message_screen.run
        ),
    }
