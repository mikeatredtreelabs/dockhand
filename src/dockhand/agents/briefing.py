"""The operations briefing agent: a short daily summary for a 3PL's operations team.

It answers "what needs us today?": the open exceptions and what Dockhand has done about
each, what waits for a person, late orders and unrouted messages, how each agent is doing,
and the month's AI budget. It only reads, and takes no action (decision 0018).

Code counts, the model explains. Its two tools (tools/briefing.py) return figures that
code has already added up and put in order; the model picks out what matters and says it
in plain words. So a number in a briefing comes from code, never from the model's
arithmetic, and the evals can check the model copied it faithfully.

Its scope is the whole 3PL with no brand (common.py, run_warehouse_agent). It is run on
demand, and each finished briefing is saved for the operations console (Phase 5):

    uv run python -m dockhand.briefing          # write today's briefing
    uv run python -m dockhand.briefing --list   # the saved ones
"""

from dockhand.agents.common import AgentDefinition
from dockhand.agents.prompt_files import load_prompt

# The job description Claude reads first, in its own prompt file (decision 0029)
INSTRUCTIONS = load_prompt("briefing")

TOOL_NAMES = ["get_open_exceptions", "get_metrics"]


def describe_task(threepl_id: str) -> str:
    return (
        f"Write today's operations briefing for 3PL {threepl_id}. Start with "
        "get_open_exceptions, then get_metrics."
    )


BRIEFING = AgentDefinition(
    name="briefing",
    exception_type=None,  # it works on the whole warehouse, not one exception
    instructions=INSTRUCTIONS,
    tool_names=TOOL_NAMES,
    describe_task=describe_task,
    works_on="warehouse",
)
