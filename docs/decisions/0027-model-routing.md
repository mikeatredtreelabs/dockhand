# 0027: Model routing

- **Status:** Accepted
- **Date:** 2026-12-11

## Context

Phase 6 starts with model routing: routine work on a fast, cheap model, judgment calls on a stronger one. Until now every run used Claude Sonnet through `claude -p --model sonnet`. Which models handle which work was an open decision for the owner.

The owner asked for the way the industry does it, with one requirement above the others: when a new model comes out, or a model's prices change, swapping it in or updating the price must be easy.

Prices on 2026-12-11, per million tokens in / out: Claude Haiku 5.5 $0.10 / $0.50, Claude Sonnet 5.5 $2 / $10, Claude Opus 5.5 $4 / $20. All three run through `claude -p` on the subscription (checked), and `claude -p` takes `--effort low|medium|high`.

## Options considered

| Approach | How it works | Verdict |
|---|---|---|
| Fixed model per agent, in code | Each agent definition names a model | Every swap is a code change in several places |
| Fixed route per agent, in a policy file | A table maps each agent to a model | Simple and readable, but every agent names a model, so a new model means editing every row |
| **Tiers plus a catalog, in a policy file** | Agents name a tier; one catalog maps tiers to pinned model ids with prices | **Chosen**: the pattern model gateways (LiteLLM, OpenRouter, Vercel AI Gateway) use. A swap is one line, a price change is one number |
| Rules at the start of a run | Pick the tier from the case, for example its value | **Added** on top: one rule, an exception worth more than the 3PL's approval limit starts one tier up |
| Escalation ("cascade") | Start cheap; move up when the model struggles | **Added**, mid-run (not by starting again): an unusable reply or an unreachable model moves the rest of the run up a tier |
| A trained router | A model or classifier picks the model per request | Rejected: needs much more data, and is hard to explain and test |

## Decision

- **`policies/models.toml`** holds a catalog (provider, pinned model id, input, output, cache write and cache read prices), three tiers (`fast` = Haiku 5.5, `standard` = Sonnet 5.5, `strong` = Opus 5.5, the owner's choice of all three), the escalation order, a `[default]` route and one route per agent (tier, optional effort, `escalate`, `step_up_above_limit`, reason). It is checked when loaded, like the permission policy.
- **Pinned model ids**, never aliases, so a new release changes nothing until it is tested.
- **Costs are computed from the catalog's prices**, for every model Claude Code reports using in a call. Claude Code's own figure is kept beside it on each `model_call` event.
- **Cheaper tiers are earned through evals.** No route sets an effort (the model's default, as before). Every agent was scored on Haiku 5.5 (2026-12-11, one run per scenario); the five that passed every scenario moved to `fast`: supervisor (8 of 8), receiving (8 of 8), fulfillment (7 of 7), brand support (7 of 7) and briefing (5 of 5), together about $0.20 against $3.30 on Sonnet. Inventory (4 of 7), damage (4 of 7) and billing (6 of 7) stay on `standard`. `step_up_above_limit` is on for the agents that work valued exceptions (receiving, inventory, fulfillment, damage, billing), so a receiving shortage or short pick worth more than the approval limit starts on Sonnet. (Damage was taken off on 2026-12-16, decision 0032: on Opus its runs reached the run's dollar limit before acting.)
- **Escalation** on an unusable reply (the repair turn goes to the stronger model) or an unreachable model (the turn is tried once more, a tier up). Not when a run nears its limits: a costlier last turn could break the run's dollar limit.
- **Recorded**: `model_routed` and `model_escalated` events, the model on every `model_call`, the policy's fingerprint; a Cost by model table on the console's dashboard.
- **Evals take `--model KEY`** to score an agent on any catalog model, with no escalation.
- The eval database's budget is $15 for December 2026 (from $12) to score every agent on Haiku. In January set it back to $5.

## Consequences

- Swapping a model or updating a price is an edit to one file plus an eval run; no code changes.
- A second provider is one more branch in `routing.build_client` and catalog entries that name it.
- Routing can make runs cheaper only where evals prove the cheaper tier is as good. The route table records why each agent is where it is.
- The demo on Vercel makes no model calls (decision 0026), so routing shows there only through recorded runs.
- Prices are maintained by hand; a stale price makes recorded costs wrong until it is edited.
