"""Every agent's instructions: one prompt file each, written once for any 3PL.

The instructions live in agents/prompts/<agent>.md (decision 0029). The 3PL's name is a
blank, filled in from the 3PL's own record when a run starts (decision 0028), so the same
agent serves every tenant and no tenant's name is written into a prompt.
"""

import importlib

import pytest

from dockhand.agents import prompt_files
from dockhand.agents.common import THREEPL_NAME, instructions_for
from dockhand.agents.prompt_files import PromptFileError, load_prompt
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
    "reply_check",  # the checkers (decision 0039)
    "message_screen",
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


@pytest.mark.parametrize("module", AGENT_MODULES)
def test_each_agent_reads_its_own_prompt_file(module):
    assert instructions_of(module) == load_prompt(module)


def test_every_prompt_file_belongs_to_an_agent():
    files = {f.name for f in prompt_files.PROMPTS.iterdir() if f.name.endswith(".md")}
    assert files == {f"{module}.md" for module in AGENT_MODULES}


def test_a_missing_prompt_file_stops_at_start():
    with pytest.raises(PromptFileError):
        load_prompt("no_such_agent")


def test_an_empty_prompt_file_stops_at_start(tmp_path, monkeypatch):
    (tmp_path / "quiet.md").write_text("   ", encoding="utf-8")
    monkeypatch.setattr(prompt_files, "PROMPTS", tmp_path)
    with pytest.raises(PromptFileError):
        load_prompt("quiet")
