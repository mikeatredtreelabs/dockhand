# 0033: Evals that block a merge

## Context

Phase 6 promises "evals that block releases when quality drops". Until now evals ran only by hand: after changing an agent's instructions, knowledge, model or the harness, someone had to remember to run them, and nothing stopped a pull request that made an agent worse from merging. Decision 0032 showed the cost: every agent's task changed, and only one agent's evals were rerun.

Three constraints shaped the design:

- **No API key** (the owner's rule, decision 0003). The software factory already runs Claude Code in GitHub Actions on the owner's subscription with `CLAUDE_CODE_OAUTH_TOKEN`, so CI can run evals on the subscription as well. It isn't billed, but it uses the plan's limits.
- **Evals vary.** The same scenario can pass and fail on two runs of the same model, so one unlucky answer shouldn't block a merge.
- **Cost.** All eight agents cost about $5 API-equivalent per run, so running every agent on every pull request would waste the plan's limits on docs and web changes.

## Options

1. **Run every agent's evals on every pull request.** Simplest, but about $5 even for a typo in the docs.
2. **Run evals by hand and commit the result; CI checks the result file.** No model calls in CI, but the result could be stale or edited by hand, and it relies on someone remembering.
3. **Work out which agents a change could affect, run only those in CI, and compare with committed baselines.** (Chosen.)
4. **A label to start the evals.** The owner chose automatic runs instead.

## Choice

Option 3, automatic on every pull request into `main` (the owner's choice).

- `src/dockhand/evals/gate.py` lists the changed files (`git diff origin/main...HEAD`) and applies plain rules. An agent's prompt file, code, eval loader or scenarios affect that agent; a tool file affects every agent that uses one of its tools (worked out from the tools themselves); a knowledge document affects the six agents that search the knowledge base; the harness, policies, warehouse, shared runner, run ledger, approvals and dependencies affect all eight. A file under `src/dockhand/` that no rule names affects all eight, so a new kind of file can't slip past. The web app, the API, the MCP server, accounts, docs, tests and workflows affect none.
- The affected agents' scenarios run once on a fresh eval database in CI. A scenario that fails is run once more and counts as failed only if it fails both times.
- `src/dockhand/evals/baselines.toml` holds each agent's accepted number of passing scenarios (today every scenario: 8, 7, 7, 7, 7, 7, 5, 8). Fewer passes fails the check. Changing a baseline is a line in the pull request, with its reason beside it.
- `.github/workflows/evals.yml` runs the gate as a required check. When no agent is affected it finishes without installing Claude Code or calling the model. Otherwise it checks that the pull request comes from a branch of this repository, opened by the owner or the Claude app (GitHub never gives secrets to pull requests from forks either), installs a pinned Claude Code, and runs the gate with the subscription token in that one step only. The workflow can only read the repository. Each run's eval ledger is new, with a $10 cap (`EVAL_MONTHLY_USD`).
- The workflow also has a **Run workflow** button (`workflow_dispatch`, owner only) that runs chosen agents' evals, or all, in CI: for checks like the January reruns.
- The eval command (`python -m dockhand.evals`) was split into functions the gate reuses (`set_up_database`, `run_agent_evals`, `scenarios_for`); its behaviour is unchanged.

## Consequences

- A pull request that lowers an affected agent's score can't be merged; the job's summary shows each agent's passes, baseline and cost.
- Docs, web and API pull requests cost nothing.
- A harness change runs all eight agents: about $5 API-equivalent and 30 to 40 minutes. Evals use the owner's plan limits, shared with interactive use.
- The rules are a judgment about what can change an agent's behaviour. They err towards running more, and their tests (`tests/test_eval_gate.py`) pin the important cases.
- One retry hides a scenario that fails half the time. The gate catches a real drop, not flakiness; `--repeat` by hand measures consistency.
- The gate's own tooling (`evals/__main__.py`, `gate.py`, `baselines.toml`) affects no agent, so this pull request itself runs no evals. A run of the briefing agent through the gate locally passed 5 of 5 ($0.03).
- The token is the owner's personal subscription token. A team would use a service account or an API key with a spending limit, as the software factory's notes say.
