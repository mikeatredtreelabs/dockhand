"""Every agent's instructions are written once, for any 3PL (agents/common.py).

The 3PL's name is a blank, filled in from the 3PL's own record when a run starts, so the
same agent serves every tenant and no tenant's name is written into the code.
"""

import importlib

import pytest

from dockhand.agents.common import THREEPL_NAME, instructions_for
from dockhand.warehouse import catalog

AGENT_MODULES = [
    "supervisor",
    "receiving",
    "inventory",
    "fulfillment",
    "damage",
    "billing",
    "brand_support",
    "briefing",
]


def instructions_of(module: str) -> str:
    return importlib.import_module(f"dockhand.agents.{module}").INSTRUCTIONS


@pytest.mark.parametrize("module", AGENT_MODULES)
def test_instructions_name_no_3pl(module):
    text = instructions_of(module)

    assert THREEPL_NAME in text
    for name in (catalog.THREEPL_NAME, catalog.OTHER_THREEPL_NAME, "Red Clay", "Harbor Point"):
        assert name not in text


def test_the_blank_is_filled_with_the_runs_own_3pl(agent_conn):
    text = instructions_of("brand_support")

    red_clay = instructions_for(text, agent_conn, catalog.THREEPL_ID)
    harbor_point = instructions_for(text, agent_conn, catalog.OTHER_THREEPL_ID)

    assert THREEPL_NAME not in red_clay and THREEPL_NAME not in harbor_point
    assert f'signed "{catalog.THREEPL_NAME}"' in red_clay
    assert f'signed "{catalog.OTHER_THREEPL_NAME}"' in harbor_point
    assert catalog.THREEPL_NAME not in harbor_point


def test_an_unknown_3pl_is_refused(agent_conn):
    with pytest.raises(LookupError):
        instructions_for(instructions_of("receiving"), agent_conn, "no-such-3pl")
