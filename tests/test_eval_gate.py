"""The eval gate (evals/gate.py, decision 0033): which agents a change could affect, the
baselines, and the pass or fail rule. No model and no database: those run in CI."""

from pathlib import Path

from dockhand.evals.gate import (
    AgentResult,
    affected_agents,
    all_agent_names,
    load_baselines,
    summary,
    tools_by_file,
)
from dockhand.evals.scenarios import scenario_files

EVERYONE = set(all_agent_names())


def test_docs_web_api_and_tests_affect_no_agent():
    changed = [
        "docs/harness/01-agent-loop.md",
        "web/app/page.tsx",
        "tests/test_budgets.py",
        "src/dockhand/api/main.py",
        "src/dockhand/mcp/server.py",
        ".github/workflows/ci.yml",
        "AGENTS.md",
    ]
    assert affected_agents(changed) == set()


def test_an_agents_prompt_or_code_affects_only_that_agent():
    assert affected_agents(["src/dockhand/agents/prompts/damage.md"]) == {"damage"}
    assert affected_agents(["src/dockhand/agents/billing.py"]) == {"billing"}
    assert affected_agents(["src/dockhand/evals/scenarios/briefing/01-quiet-day.toml"]) == {
        "briefing"
    }


def test_a_tool_file_affects_every_agent_that_uses_one_of_its_tools():
    # get_order is in the fulfillment file and brand support uses it too
    assert affected_agents(["src/dockhand/tools/fulfillment.py"]) == {
        "fulfillment",
        "brand_support",
    }
    assert affected_agents(["src/dockhand/tools/routing.py"]) == {"supervisor"}


def test_every_tool_file_is_known():
    files = tools_by_file()
    assert all(Path(path).exists() for path in files)
    assert "src/dockhand/tools/damage.py" in files


def test_a_knowledge_document_affects_the_agents_that_search_it():
    affected = affected_agents(["src/dockhand/knowledge/demo/damaged-goods.md"])
    assert affected == EVERYONE - {"supervisor", "briefing"}


def test_the_harness_policies_and_dependencies_affect_every_agent():
    for path in ["src/dockhand/harness/loop.py", "policies/models.toml", "uv.lock"]:
        assert affected_agents([path]) == EVERYONE


def test_a_file_no_rule_names_counts_as_affecting_every_agent():
    assert affected_agents(["src/dockhand/something_new/module.py"]) == EVERYONE


def test_an_eval_loader_also_affects_the_supervisor_which_reuses_it():
    assert affected_agents(["src/dockhand/evals/inventory.py"]) == {"inventory", "supervisor"}


def test_every_agent_has_a_baseline_no_higher_than_its_scenarios():
    baselines = load_baselines()
    assert set(baselines) == EVERYONE
    for agent, passed in baselines.items():
        assert 0 < passed <= len(scenario_files(agent)), agent


def test_fewer_passes_than_the_baseline_fails_the_gate():
    assert AgentResult("damage", baseline=7, passed=7, total=7, cost_usd=1.0).ok
    assert not AgentResult("damage", baseline=7, passed=6, total=7, cost_usd=1.0).ok
    table = summary([AgentResult("damage", 7, 6, 7, 1.0)])
    assert "below baseline" in table
