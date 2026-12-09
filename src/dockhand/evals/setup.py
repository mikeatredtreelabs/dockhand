"""What every agent's evals share: the fixed start time, and how an agent plugs into evals.

Each agent with evals has an eval module (receiving.py, inventory.py, fulfillment.py,
damage.py, billing.py, brand_support.py, briefing.py) with two functions: `check` refuses a
scenario with a mistake in it, before any model call, and `load` puts the scenario into the
warehouse tables and returns what to work on: an exception's number, for brand support a
brand's message's, for the briefing the 3PL's id. Setup uses the development user, like the
simulator; the agent still reads as the read-only agent user.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import psycopg

from dockhand.agents.common import AgentDefinition
from dockhand.evals.scenarios import Scenario, load_scenario, scenario_files

# Fixed times, so every run sees the same documents
START_TIME = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)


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
    from dockhand.agents.receiving import RECEIVING
    from dockhand.evals import (
        billing,
        brand_support,
        briefing,
        damage,
        fulfillment,
        inventory,
        receiving,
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
    }
