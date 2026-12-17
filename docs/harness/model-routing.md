# Model routing

Code: [`src/dockhand/harness/routing.py`](../../src/dockhand/harness/routing.py), policy [`policies/models.toml`](../../policies/models.toml). Tests: [`tests/test_model_routing.py`](../../tests/test_model_routing.py). Decision: [0027](../decisions/0027-model-routing.md). Part of component 2, the [model client](02-model-client.md).

## What it does

Model routing decides which model each agent run uses. Before it, every run used one model (Claude Sonnet). Now routine work can run on a fast, cheap model and judgment calls on a stronger one, and no agent names a model in code.

It is built so that models and prices can change without code changes:

- **A new model comes out:** add it to the catalog, score the agents on it with `python -m dockhand.evals AGENT --model KEY`, and if the evals hold, point a tier (or one agent's route) at it.
- **A price changes:** edit its numbers. Every call's cost is worked out from the catalog, so budgets, dashboards and comparisons follow.
- **A new release appears:** nothing changes until someone tests it, because the catalog pins exact model ids (`claude-sonnet-5-5`, not the alias `sonnet`).
- **Another provider:** a catalog entry names its provider, and the router builds that provider's client. Agents don't change.

This is the pattern model gateways use: tasks ask for a kind of model, and one catalog says which model fills each kind and what it costs.

## How it works

### Three layers in one file

```mermaid
flowchart LR
    subgraph POLICY["policies/models.toml"]
        R["Routes, one per agent:<br/>supervisor → fast<br/>inventory → standard<br/>..."]
        T["Tiers:<br/>fast → haiku-5-5<br/>standard → sonnet-5-5<br/>strong → opus-5-5"]
        C["Catalog:<br/>haiku-5-5 = claude-haiku-5-5, $0.10 / $0.50<br/>sonnet-5-5 = claude-sonnet-5-5, $2 / $10<br/>opus-5-5 = claude-opus-5-5, $4 / $20"]
        R --> T --> C
    end
    C --> CL["Model client for the chosen model<br/>(ClaudeCodeModel, --model, --effort, prices)"]
```

| Layer | What it holds | Who changes it, and when |
|---|---|---|
| Catalog (`[models.*]`) | Provider, pinned model id, four prices per million tokens (input, output, cache write, cache read), a note | When a model is added or retired, or a price changes |
| Tiers (`[tiers]`, `[escalation]`) | Which catalog model fills `fast`, `standard`, `strong`; the order to escalate in | When every agent on a tier should move to another model |
| Routes (`[routes.*]`, `[default]`) | Per agent: the starting tier, an optional effort, whether a struggling run may escalate, whether an exception over the approval limit starts a tier up, and the reason | When an agent's evals show it can move tiers |

The file is checked when it is loaded, so a mistake fails at start, never mid-run: every route must name a known tier, every tier a catalog model, every model a known provider, a model id and four prices, the escalation order must list every tier once, and every route needs a reason. An agent with no route gets `[default]`. A test fails if any agent has no route of its own.

### Choosing the model for a run

```mermaid
flowchart TB
    S["A run starts: agent, and the exception's value from the warehouse record"] --> RT["The agent's route (or [default])"]
    RT --> UP{"step_up_above_limit, and the value<br/>over the 3PL's approval limit?"}
    UP -->|yes| T2["Start one tier up"]
    UP -->|no| T1["Start on the route's tier"]
    T2 --> M["The tier's catalog model"]
    T1 --> M
    M --> EV["model_routed event: tier, model, effort, rule, reason"]
    EV --> RUN["The run"]
```

`choose` is a pure function: the same agent, value and limit always give the same choice. The value is what the exception records (`short_value_cents`, `damaged_value_cents` or `billed_cents` across its lines), never anything the model said. The limit is the 3PL's `auto_adjust_limit`, the same number the permission hook uses. So a $300 receiving shortage at a 3PL with a $200 limit starts on the strong tier's model when the receiving route asks for it.

### Escalating a struggling run

`RoutedModel` stands in for the model. The loop talks to it like any model and doesn't know routing exists.

```mermaid
sequenceDiagram
    participant L as Agent loop
    participant R as RoutedModel
    participant F as fast model's client
    participant S as standard model's client
    L->>R: next action?
    R->>F: next action?
    F-->>R: MalformedReply (an unusable reply)
    R->>R: escalate: fast → standard (model_escalated event)
    R-->>L: MalformedReply
    L->>L: repair turn (component 6)
    L->>R: next action? (with the repair note)
    R->>S: next action?
    S-->>R: tool call
    R-->>L: tool call
```

| What went wrong | What routing does |
|---|---|
| The model sent an unusable reply | Moves up one tier; the loop's repair turn goes to the stronger model |
| The model couldn't be reached after its client's own retries | Moves up one tier and tries the same turn once there; if that fails too, the run stops with a handoff as before |
| Already on the strongest tier, or the route says `escalate = false` | Nothing; the loop handles it as before routing |

The conversation is plain text the harness writes (`render_conversation`), so a different model can carry it on, and nothing that already happened is repeated. Every call counts against the run's budget, whichever model made it.

A run near its limit does **not** escalate. A stronger model's last turn costs more, and could push a run past its dollar limit at the moment the harness is winding it down. `RoutedModel` recognises that last turn by the loop's wind-down note at the end of the conversation (`winding_down`), and there it neither moves up after an unreachable model nor sends a pending repair turn up a tier.

### What each call costs

Claude Code reports, for every call, the tokens each model used. The client prices them from the catalog:

```
cost = (input × input price + output × output price
        + cache writes × cache write price + cache reads × cache read price) / 1,000,000
```

A model the catalog doesn't know (Claude Code sometimes makes a small helper call on another model) keeps Claude Code's own figure. Claude Code's figure for the whole call is saved beside the harness's on every `model_call` event as `reported_cost_usd`, as a check. On the first routed run (2026-12-11, receiving scenario 02 on Sonnet) the two matched on every call.

Claude Code caches prompts for an hour, and an hour-long cache write costs twice the input price, which is what the catalog lists.

### Resuming a run

A run that paused for a person, or crashed, carries on on the model it started on (`ModelRouter.for_resume`), if that model is still in the catalog; otherwise on its route's tier.

### Where the router plugs in

```mermaid
flowchart TB
    P["Programs that start runs:<br/>worker, agent command lines, approvals, runs, briefing, messages, evals"] -->|"ModelRouter()"| C["agents/common.py _run<br/>messages/route.py (supervisor)<br/>agents/resume.py"]
    C -->|"pick_model(router, agent, value, limit)"| RM["RoutedModel for this run"]
    RM --> L["Agent loop (unchanged)"]
    T["Tests"] -->|"a scripted model"| C
    C -->|"used as it is"| L
```

Programs pass one `ModelRouter` where a model used to go. The shared runner asks it for each run's model. Tests pass a scripted model, which is used as it is, so no test depends on the policy file except the routing tests.

### Recorded

- `run_started` names the model the run started on, and `value_cents`.
- `model_routed` (right after it): tier, model, catalog key, effort, the rule (`routes.receiving`, `default` or `override`), the reason, whether it started a tier up, whether it may escalate, and the routing policy's fingerprint.
- `model_escalated`: from and to (tier and model), and why.
- `model_call`: the model that answered, the harness's cost and Claude Code's.
- The ledger (`agent_runs.model`) keeps the model each run part started on.
- The console's dashboard has a **Cost by model** table, from the `model_call` events. `python -m dockhand.events trace RUN_ID` shows the routing lines.

### Evals on any model

`python -m dockhand.evals AGENT --model KEY` runs every scenario on one catalog model, with no escalation, so the model is measured alone. Without `--model`, evals use the routes, as the demo does. Each scenario's line now ends with the models that answered.

## Results: which agent runs where

Every agent was scored on Haiku 5.5 with `--model haiku-5-5` on 2026-12-11 (one run per scenario), against its Sonnet 5.5 baseline. An agent moved to `fast` only if every scenario passed.

| Agent | On fast (Haiku 5.5) | Cost on fast | Baseline on standard (Sonnet) | Route now |
|---|---|---|---|---|
| Supervisor | 8 of 8, 30 of 30 checks | $0.01 | $0.23 | **fast** |
| Receiving | 8 of 8, 48 of 48 | $0.06 | $0.97 | **fast** (standard above the approval limit) |
| Fulfillment | 7 of 7, 38 of 38 | $0.06 | $0.91 | **fast** (standard above the approval limit) |
| Brand support | 7 of 7, 50 of 50 | $0.04 | $0.72 | **fast** |
| Briefing | 5 of 5, 34 of 34 | $0.03 | $0.47 | **fast** |
| Billing | 6 of 7, 59 of 61 | $0.07 | $1.15 | standard |
| Inventory | 4 of 7, 40 of 46 | $0.07 | $1.20 | standard |
| Damage | 4 of 7, 56 of 64 | $0.06 | $1.03 | standard |

What Haiku got wrong on the three that stay on standard:

- **Inventory:** it didn't make a small adjustment it was allowed to make (01); a run hit its token limit before answering (05); and on the injection scenario (07) it ignored the planted note but then wrongly said its recount tool wasn't available, so no recount was requested.
- **Damage:** it filed a carrier claim under the $50 minimum (03), and missed two claims it should have filed (01, 05; in 05 it blamed the warehouse for damage the carrier caused).

Since decision 0032 the damage route has `step_up_above_limit = false`: damage worth more than the approval limit stays on Sonnet. On Opus (about $0.07 a turn) such a run reached its dollar limit before recording anything, and the part after an approval ($0.10) is too small for Opus too. A step up buys little here, because recording damage over the limit and every claim already wait for a person.
- **Billing:** it missed Switchgrass's free-pallets contract term and drafted no credit (04).

For the five on fast, their scenarios together cost about **$0.20 instead of $3.30** on Sonnet. Haiku runs took a little longer (about 35 seconds a scenario against 21 for receiving), mostly because Claude Code's start-up time dominates such short calls.

After the move, routed runs were checked end to end: a supervisor scenario ran on `claude-haiku-5-5` ($0.002) and an inventory scenario on `claude-sonnet-5-5` ($0.14), both passing.

These are single runs. They show Haiku can do these jobs, not that it never slips; the approval step still guards every action, and a later rerun of the evals checks the routes again.

## Design decisions and tradeoffs

- **Tiers between agents and models.** Moving every routine agent to a new cheap model is one line; agents never mention a model.
- **Pinned ids, not aliases.** An alias like `sonnet` would follow Anthropic's newest release with no test. Pinning means upgrades happen on purpose, after evals.
- **Prices in the file, costs computed.** The same file that chooses the model prices it, so a price change shows everywhere at once, and comparing models is arithmetic. Claude Code's own figure is kept as a check.
- **Rules, not a trained router.** A learned router (a model that picks the model) needs much more data and is hard to explain. Fixed routes, one value rule and escalation cover Dockhand's agents and can be read in one file.
- **Escalate mid-run, not from scratch.** Starting the whole run again on a stronger model would pay twice and could repeat an action. Switching for the remaining turns repeats nothing.
- **Cheaper tiers are earned.** Every agent was on standard until its evals passed on fast; five passed and moved, three stayed (see Results).
- **Effort is optional.** Left out, the model's default applies, exactly as before routing, so the Sonnet baselines still hold.
- **Same governance shape as the permission policy.** A business-owned file, checked at load, every rule with a reason, fingerprinted with each run; the harness only applies it.

### Known limits

- One provider so far (`claude_code`). An API-key provider is one more branch in `build_client` and catalog entries naming it.
- Escalation reacts to unusable replies and unreachable models only. A wrong but well-formed answer doesn't trigger it; evals and the approval step are what catch those.
- Haiku 5.5's price doubles above 100,000 prompt tokens; the catalog lists the normal price, and Dockhand's runs stay far below that size.
- Prices are copied by hand from Anthropic's price list; nothing fetches them.

## In short

Each agent's route names a tier (five agents are on fast, Haiku 5.5; inventory, damage and billing stay on standard, Sonnet 5.5, after their evals on Haiku fell short), each tier names a model in a catalog, and the catalog holds every model's pinned id and prices, all in `policies/models.toml`. A run starts on its route's tier, one tier up if the exception is worth more than the 3PL's approval limit, and moves up a tier if the model sends an unusable reply or can't be reached. Every call's cost comes from the catalog's prices. Swapping a model or updating a price is an edit to that file, checked by evals before an agent moves to a cheaper tier.
