"""The eval gate: a pull request may not lower an agent's eval score (decision 0033).

CI runs this on every pull request (.github/workflows/evals.yml):

    uv run python -m dockhand.evals.gate --base origin/main          # run the affected agents
    uv run python -m dockhand.evals.gate --base origin/main --list   # only say which ones
    uv run python -m dockhand.evals.gate --agents damage,billing     # chosen agents ('all')

Three steps:

1. Which agents could this change affect? `affected_agents` reads the changed files and
   applies plain rules: an agent's prompt file, code, scenarios or eval loader affect that
   agent; a tool file affects every agent that uses one of its tools; a knowledge document
   affects every agent that searches the knowledge base; the harness, the policies, the
   warehouse, the shared runner and the dependencies affect all of them. A file under
   src/dockhand/ that no rule names counts as affecting all of them, so a new kind of file
   can't slip past the gate unnoticed. The web app, the API, docs and tests affect none.
2. Run those agents' evals, with the real model, on a fresh eval database. A scenario that
   fails is run once more and counts as failed only if it fails both times: the model's
   answers vary, and one unlucky answer shouldn't block a merge.
3. Compare each agent's passes with its baseline in baselines.toml. Fewer passes fails the
   gate, and the pull request can't be merged. Changing a baseline is a visible line in the
   pull request, which the owner reviews like any other change.
"""

import argparse
import os
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

from dockhand.evals import supervisor
from dockhand.evals.setup import eval_agents
from dockhand.tools.actions import action_tools
from dockhand.tools.billing import billing_tools
from dockhand.tools.brand_support import brand_support_tools
from dockhand.tools.briefing import briefing_tools
from dockhand.tools.damage import damage_tools
from dockhand.tools.fulfillment import fulfillment_tools
from dockhand.tools.inventory import inventory_tools
from dockhand.tools.warehouse import warehouse_tools

BASELINES_FILE = Path(__file__).with_name("baselines.toml")

# Changes to these affect every agent: the harness and everything it runs on
AFFECTS_ALL = (
    "src/dockhand/harness/",
    "src/dockhand/agents/common.py",
    "src/dockhand/agents/clock.py",
    "src/dockhand/agents/prompt_files.py",
    "src/dockhand/agents/registry.py",
    "src/dockhand/agents/resume.py",
    "src/dockhand/approvals/",
    "src/dockhand/runs/",
    "src/dockhand/events/",
    "src/dockhand/warehouse/",
    "src/dockhand/knowledge/",  # the loader and search code; the documents have their own rule
    "src/dockhand/tenancy.py",
    "src/dockhand/tenancy.sql",
    "src/dockhand/evals/runner.py",
    "src/dockhand/evals/setup.py",
    "src/dockhand/evals/scenarios.py",
    "policies/",
    "pyproject.toml",
    "uv.lock",
)

# Changes to these affect no agent: other parts of the product, and the gate's own tooling
AFFECTS_NONE = (
    "src/dockhand/api/",
    "src/dockhand/accounts/",
    "src/dockhand/mcp/",
    "src/dockhand/services/",
    "src/dockhand/sales/",
    "src/dockhand/hosting/",
    "src/dockhand/worker/",
    "src/dockhand/evals/__main__.py",
    "src/dockhand/evals/gate.py",
    "src/dockhand/evals/baselines.toml",
    "src/dockhand/factory/",  # the software factory page reads GitHub (decision 0040)
    "src/dockhand/reply_numbers.py",  # the approval page's numbers check (decision 0039)
    "src/dockhand/__init__.py",
    "src/dockhand/agents/__init__.py",
)

KNOWLEDGE_DOCUMENTS = "src/dockhand/knowledge/demo/"

# Agent code and data that belong to one agent, by agent name
AGENT_FILES = {
    "supervisor": (
        "src/dockhand/agents/supervisor.py",
        "src/dockhand/agents/prompts/supervisor.md",
        "src/dockhand/tools/routing.py",
        "src/dockhand/messages/",
        "src/dockhand/evals/supervisor.py",
        "src/dockhand/evals/scenarios/supervisor/",
    ),
}

# Files an agent owns besides the usual four (its code, prompt, eval loader and scenarios)
EXTRA_FILES = {"briefing": ("src/dockhand/briefing/",)}


@dataclass(frozen=True)
class AgentResult:
    """One agent's gate result."""

    agent: str
    baseline: int
    passed: int
    total: int
    cost_usd: float

    @property
    def ok(self) -> bool:
        return self.passed >= self.baseline


def all_agent_names() -> list[str]:
    return sorted([*eval_agents(), supervisor.NAME])


def tools_by_file() -> dict[str, set[str]]:
    """Each tool file's path, and the names of the tools it defines."""
    specs = [
        *warehouse_tools(None),
        *inventory_tools(None),
        *fulfillment_tools(None),
        *action_tools(None),
        *damage_tools(None, None),
        *billing_tools(None, None),
        *brand_support_tools(None, None),
        *briefing_tools(None),
    ]
    files: dict[str, set[str]] = {}
    for spec in specs:
        path = "src/" + spec.handler.__module__.replace(".", "/") + ".py"
        files.setdefault(path, set()).add(spec.name)
    return files


def files_for(agent: str) -> tuple[str, ...]:
    """The files that belong to one agent alone."""
    if agent in AGENT_FILES:
        return AGENT_FILES[agent]
    return (
        f"src/dockhand/agents/{agent}.py",
        f"src/dockhand/agents/prompts/{agent}.md",
        f"src/dockhand/evals/{agent}.py",
        f"src/dockhand/evals/scenarios/{agent}/",
        *EXTRA_FILES.get(agent, ()),
    )


def affected_agents(changed: list[str]) -> set[str]:
    """The agents whose evals a change to these files could move (forward slashes)."""
    agents = eval_agents()
    everyone = set(all_agent_names())
    tool_files = tools_by_file()
    affected: set[str] = set()
    for path in changed:
        if path.startswith(AFFECTS_NONE):
            continue
        if path.startswith(KNOWLEDGE_DOCUMENTS):
            # Every agent that searches the knowledge base: the supervisor and the briefing
            # agent don't (decision 0018), and the eval loaders give them no knowledge
            affected |= {name for name in agents if name != "briefing"}
            continue
        if path.startswith(AFFECTS_ALL):
            return everyone
        owners = {name for name in everyone if path.startswith(files_for(name))}
        if owners:
            affected |= owners
            # The supervisor's scenarios load other agents' exceptions with their loaders
            if path.startswith("src/dockhand/evals/") and path.endswith(".py"):
                affected.add(supervisor.NAME)
            continue
        if path in tool_files:
            names = tool_files[path]
            affected |= {n for n, e in agents.items() if names & set(e.agent.tool_names)}
            continue
        if path.startswith("src/dockhand/"):
            return everyone  # no rule names it: assume the worst
        # Anything outside the package (web/, docs/, tests/, .github/) changes no agent
    return affected


def changed_files(base: str) -> list[str]:
    """The files this branch changes compared with `base` (for example origin/main)."""
    out = subprocess.run(  # noqa: S603 - fixed git arguments; base is a branch name from CI
        ["git", "diff", "--name-only", f"{base}...HEAD"],  # noqa: S607 - git from PATH
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [line.strip().replace("\\", "/") for line in out.splitlines() if line.strip()]


def load_baselines() -> dict[str, int]:
    """Each agent's accepted number of passing scenarios."""
    with BASELINES_FILE.open("rb") as file:
        data = tomllib.load(file)
    return {name: int(entry["passed"]) for name, entry in data.items()}


def run_gate(agents: list[str], baselines: dict[str, int]) -> list[AgentResult]:
    """Run each agent's scenarios, retry each failure once, and compare with its baseline."""
    # Imported here: listing the affected agents needs no database or model
    from dockhand.evals.__main__ import run_agent_evals, scenarios_for, set_up_database
    from dockhand.harness.routing import ModelRouter

    set_up_database(reset_budget=False)
    router = ModelRouter()
    results = []
    for agent in agents:
        print(f"\n== {agent} ==")
        scenarios = scenarios_for(agent)
        first = run_agent_evals(agent, scenarios, router)
        failed_ids = {r.scenario_id for r in first.results if not r.passed}
        cost = first.cost_usd
        still_failed = failed_ids
        if failed_ids:
            print(f"   retrying {len(failed_ids)} failed scenario(s) once")
            retry = run_agent_evals(agent, [s for s in scenarios if s.id in failed_ids], router)
            cost += retry.cost_usd
            still_failed = {r.scenario_id for r in retry.results if not r.passed}
        results.append(
            AgentResult(
                agent=agent,
                baseline=baselines[agent],
                passed=len(scenarios) - len(still_failed),
                total=len(scenarios),
                cost_usd=cost,
            )
        )
    return results


def summary(results: list[AgentResult]) -> str:
    """A Markdown table of the results, for the CI job's summary page."""
    lines = ["| Agent | Passed | Baseline | Cost | Result |", "|---|---|---|---|---|"]
    for r in results:
        verdict = "ok" if r.ok else "**below baseline**"
        lines.append(
            f"| {r.agent} | {r.passed} of {r.total} | {r.baseline} | ${r.cost_usd:.2f} | "
            f"{verdict} |"
        )
    total = sum(r.cost_usd for r in results)
    lines.append(f"\nAPI-equivalent cost: ${total:.2f} (run on the subscription, not billed).")
    return "\n".join(lines)


def notice(results: list[AgentResult]) -> str:
    """The results as one GitHub annotation line. GitHub keeps annotations where its API can
    read them, unlike the job summary, so the factory page (decision 0040) shows the scores
    from this: "::notice title=Eval gate::billing 7/7 baseline 7 ok; ..."."""
    if not results:
        return "::notice title=Eval gate::no agents affected"
    parts = [
        f"{r.agent} {r.passed}/{r.total} baseline {r.baseline} {'ok' if r.ok else 'below'}"
        for r in results
    ]
    return "::notice title=Eval gate::" + "; ".join(parts)


def _in_github_actions() -> bool:
    return os.environ.get("GITHUB_ACTIONS") == "true"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the evals a change could affect.")
    parser.add_argument("--base", default="origin/main", help="compare with this branch")
    parser.add_argument("--list", action="store_true", help="only list the affected agents")
    parser.add_argument(
        "--agents", help="run these agents (comma-separated, or 'all') instead of working it out"
    )
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    if args.agents:
        everyone = all_agent_names()
        names = everyone if args.agents.strip() == "all" else args.agents.split(",")
        agents = sorted({name.strip() for name in names if name.strip()})
        unknown = [name for name in agents if name not in everyone]
        if unknown:
            parser.error(f"unknown agent: {', '.join(unknown)}")
    else:
        agents = sorted(affected_agents(changed_files(args.base)))
    print("Agents this change could affect: " + (", ".join(agents) or "none"))
    if os.environ.get("GITHUB_OUTPUT"):  # for the workflow's next steps
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as file:
            file.write(f"agents={' '.join(agents)}\n")
    if not agents and _in_github_actions():
        print(notice([]))
    if args.list or not agents:
        return

    baselines = load_baselines()
    missing = [a for a in agents if a not in baselines]
    if missing:
        sys.exit(f"No baseline for {', '.join(missing)} in {BASELINES_FILE.name}.")

    results = run_gate(agents, baselines)
    table = summary(results)
    print("\n" + table)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as file:
            file.write("## Eval gate\n\n" + table + "\n")
    if _in_github_actions():
        print(notice(results))
    if not all(r.ok for r in results):
        sys.exit("Eval gate failed: an agent scored below its baseline.")


if __name__ == "__main__":
    main()
