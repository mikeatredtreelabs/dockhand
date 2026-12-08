"""The specialist agents, by name and by the kind of exception each one handles.

Used wherever the harness has to pick an agent from a name it was given: carrying on a
saved run (agents/resume.py), and checking a supervisor's hand-off (tools/routing.py), where
the specialist must be the one for the exception's type, whatever the model asked for.

The brand support agent works a brand's message rather than an exception, so it is not one
of the exception specialists; ALL_AGENTS adds it, for carrying on saved runs.
"""

from dockhand.agents.billing import BILLING
from dockhand.agents.brand_support import BRAND_SUPPORT
from dockhand.agents.common import AgentDefinition
from dockhand.agents.damage import DAMAGE
from dockhand.agents.fulfillment import FULFILLMENT
from dockhand.agents.inventory import INVENTORY
from dockhand.agents.receiving import RECEIVING

SPECIALISTS: dict[str, AgentDefinition] = {
    agent.name: agent for agent in (RECEIVING, INVENTORY, FULFILLMENT, DAMAGE, BILLING)
}

# Each kind of exception has exactly one specialist
BY_EXCEPTION_TYPE: dict[str, AgentDefinition] = {
    agent.exception_type: agent for agent in SPECIALISTS.values()
}

# Every agent whose run can pause and carry on: the specialists and brand support
ALL_AGENTS: dict[str, AgentDefinition] = {**SPECIALISTS, BRAND_SUPPORT.name: BRAND_SUPPORT}
