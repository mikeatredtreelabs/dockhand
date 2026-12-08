# 7. Hooks and permissions

Code: [`src/dockhand/harness/permissions.py`](../../src/dockhand/harness/permissions.py), called by the loop in [`loop.py`](../../src/dockhand/harness/loop.py). The policy: [`policies/default.toml`](../../policies/default.toml). The 3PL's settings and the approval queue: [`src/dockhand/approvals/`](../../src/dockhand/approvals/). The first acting tools: [`src/dockhand/tools/actions.py`](../../src/dockhand/tools/actions.py). Tests: [`tests/test_permissions.py`](../../tests/test_permissions.py), [`tests/test_actions.py`](../../tests/test_actions.py). Decisions: [0010](../decisions/0010-permissions.md), [0011](../decisions/0011-acting-tools-and-approvals.md).

## What it does

The model only suggests tool calls. This component is the code that decides, before each tool runs, whether it may: **allow** it, **block** it, or **hold it for a person's approval**. It is where governance is enforced.

Three things are kept apart on purpose:

| Part | What it is | Who owns it | Where it lives |
|---|---|---|---|
| **The policy** | Which tier each tool belongs to, and why | The business | `policies/default.toml` |
| **The settings** | One 3PL's numbers: which actions it has switched on, its dollar limits | Each 3PL | `dockhand.action_settings` and `dockhand.action_limits`, read into `Settings` |
| **The hook** | The code that checks every call against both | The harness | `permissions.py` |

So a 3PL can lower its limit, or the business can move a tool to a stricter tier, without changing code.

It was built in two steps ([decision 0010](../decisions/0010-permissions.md)). Step 1 added the policy file and the hook, with every tool as `read`, so nothing the agents did changed. Step 2 added the first tools that change the warehouse, the inventory agent's `request_recount` and `create_adjustment`, with each 3PL's settings and an **approval queue** for the calls held for a person ([decision 0011](../decisions/0011-acting-tools-and-approvals.md)).

## How it works

### The four tiers

| Tier | Rule | Today |
|---|---|---|
| `read` | Always allowed, within the run's 3PL and brand | The lookup tools |
| `act_within_limits` | Runs on its own if the 3PL has switched it on and its value is under the 3PL's limit; otherwise a person must approve it | `request_recount` (no dollar limit); `create_adjustment` (limit `auto_adjust_limit`: $200 for the demo 3PL); the supervisor's `assign_agent`, `assign_brand_support` and `route_to_person` (component 10); the damage agent's `record_damage` (limit `auto_adjust_limit`); the brand support agent's `escalate` (decision 0017) |
| `act_with_approval` | Never runs on its own; a person must approve it | The damage agent's `open_carrier_claim`: a claim asks an outside company for money in the 3PL's name (decision 0015); the billing agent's `draft_credit`: any credit is the 3PL's money (decision 0016); the brand support agent's `send_reply`: anything said to a brand is said in the 3PL's name (decisions 0015 and 0017) |
| `forbidden` | Never runs | `delete_records`, `change_permissions` (no such tools exist; the rules record the intent) |

A tool **not in the policy** is treated as forbidden. A new tool cannot run until someone gives it a tier.

### The policy file

```toml
version = 1

[tools.get_inventory]
tier = "read"
reason = "Looks up a product's cost, case size and where the system believes it is. Changes nothing."

[tools.delete_records]
tier = "forbidden"
reason = "Warehouse and audit records are never deleted by an agent."
```

Every rule must have a reason. `load_policy` checks the file when it is read and refuses a mistake (an unknown tier, a missing reason, a misspelled key, a `limit` on a tier that has none) instead of guessing. A rule in `act_within_limits` can name a `limit`: the name of the 3PL setting that caps its value, for example `limit = "auto_adjust_limit"`. The number itself is in the 3PL's settings, never in the policy.

TOML is read by Python's built-in `tomllib`, so no new library was needed (YAML would have needed one).

### The check, step by step

```mermaid
flowchart TB
  M["Model asks for a tool"] --> V{"Input valid?<br/>(tool system)"}
  V -->|no| E["Error result: what was wrong<br/>(no decision: nothing to decide)"]
  V -->|yes| P{"Tool in the policy?"}
  P -->|no| B["Block"]
  P -->|yes| T{"Tier?"}
  T -->|read| A["Allow"]
  T -->|forbidden| B
  T -->|act_with_approval| H["Hold for a person"]
  T -->|act_within_limits| S{"3PL switched it on,<br/>value known,<br/>and under its limit?"}
  S -->|yes| A
  S -->|no| H
  A --> R["Tool runs; result recorded<br/>as ran or failed"]
  B --> BM["Model told: not allowed (an error)"]
  H --> HM["Model told: needs approval;<br/>include it in your proposal"]
```

1. **The tool system checks the input first.** The loop asks the hook before running a tool, and the hook first runs the tool's own input check (component 3). Bad input goes back to the model as before, and no permission decision is recorded, because there was no real request to decide on. This also means the value of an action is only measured from input that has already been checked.
2. **The hook works out the value**, for rules with a limit. A *measure* is a small function for that tool which computes what the call is worth in cents, for example a quantity times the product's cost **looked up in the database**. The model never supplies the value, so it cannot understate it.
3. **`decide()` applies the policy and settings.** It is a plain function with no side effects, so each tier can be tested on its own.
4. **The outcome:**
   - **Allow:** the tool runs as before (with component 6's retries), and the decision records whether it ran or failed.
   - **Block:** the tool does not run. The model gets an error result: *"Not allowed: the harness's policy does not let agents use 'X'. ..."*.
   - **Hold:** the tool does not run. The hook hands the call to the approval queue, which saves it and gives a request number, and the model gets a normal (not error) result: *"Held for a person's approval as APR-000001: $394.20 is over this 3PL's auto_adjust_limit of $200.00. Nothing was changed. Do not ask again..."*. With checkpoints (component 9) the run then pauses, so the model never sees this message; without them (tests) it does, and the run goes on. A run without an approval queue tells the model to put the action in its proposal instead.
5. **Every decision is kept** in `RunResult.decisions`: the tool, the outcome, the rule matched, the reason, the value if measured, and whether the tool ran or failed. Each decision is also recorded in the event stream as a `permission_decision` event, so it is part of the audit trail (see `08-event-stream.md`).

### Where the hook sits in the loop

```mermaid
sequenceDiagram
  participant L as Agent loop
  participant H as Permission hook
  participant T as Tool
  L->>H: before_tool(call)
  alt allowed
    H-->>L: go ahead
    L->>T: run (with retries)
    T-->>L: result
    L->>H: after_tool(call, result)
  else blocked or held
    H-->>L: a result for the model instead
  end
  L->>L: add the result to the conversation
```

These two points, *before* and *after* each tool call, are the hooks. `after_tool` only records today; it is also where a check of the tool's output could go later (see "Self-verification" in the known gaps in `AGENTS.md`).

### The 3PL's settings

| Table | Holds | Demo 3PL |
|---|---|---|
| `dockhand.action_settings` | Which acting tools are switched on | `request_recount`, `create_adjustment`, `record_damage`, `assign_agent`, `assign_brand_support`, `route_to_person` and `escalate` on |
| `dockhand.action_limits` | Each named limit, in cents | `auto_adjust_limit` = 20,000 ($200) |

A 3PL with no rows has everything off, so every acting tool goes to a person. Changing the limit is a row change, not a code change. The demo values are in `src/dockhand/approvals/demo.py` and loaded with `python -m dockhand.approvals --reset`.

### Approvals

A held call is saved as an approval request, and a person decides later. Since component 9 the run **pauses** at the hold and carries on after the decision, with the decision as the answer to the held call (see `09-state-and-persistence.md`). The diagram shows the approval itself.

```mermaid
sequenceDiagram
  participant A as Agent run
  participant Q as Approval queue (recorder user)
  participant P as A person
  participant T as The tool (actor user)
  A->>Q: save the held call: tool, exact input, value, rule, reason, exception
  Q-->>A: APR-000001
  Note over A: run pauses (component 9)
  P->>Q: approvals approve APR-000001 --by "Dana Ruiz"
  Q->>Q: record the decision (only one per request)
  Q->>T: run exactly the recorded call, with the run's 3PL, brand and exception
  T->>T: the tool's own checks, against the warehouse as it is now
  T-->>Q: result, recorded as the outcome
  Q-->>A: the run resumes with the result as its answer
```

```
uv run python -m dockhand.approvals                    # every request, newest first
uv run python -m dockhand.approvals approve APR-000001 --by "Dana Ruiz" --note "Recount ok"
uv run python -m dockhand.approvals reject APR-000002 --by "Dana Ruiz" --note "Found it"
```

- **Exactly the recorded call.** Nothing is re-asked of the model. The call goes through the tool system again (its input is checked again) with the original run's scope, plus the approval number, which the tool records.
- **The decision is recorded first.** A call never runs without a recorded approval, and the database refuses a second decision on the same request.
- **Checked against the warehouse as it is now.** An approval given hours later runs the tool's own checks then. If a newer count of the shelf has come in, or the count was already applied, the tool refuses and changes nothing, and the refusal is recorded as the outcome.
- **The policy still applies.** If the tool has since been made forbidden or removed from the policy, approving it is refused.
- **Append-only.** Requests, decisions and outcomes are three tables that the recorder user can add to and read, never change or delete, like the run ledger. A request with no decision is pending.
- **Not yet: who may approve.** There is no sign-in until Phase 5, so the name is recorded as typed. Matching the approver's role to the value (lead, supervisor, operations manager) comes with roles.

### Every run has a policy

`run_agent` takes a `permissions` hook. If none is given, it loads the default policy. There is no way to run an agent without a policy, so a forgotten argument cannot switch governance off. The agents create the hook in `agents/common.py` and print its decisions at the end of a run:

```
Permission decisions (policy file, component 7):
   get_count_history: allow (get_count_history: read) - ran
   get_inventory: allow (get_inventory: read) - ran
   get_brand_rules: allow (get_brand_rules: read) - ran
   create_adjustment: approval (create_adjustment: act_within_limits, $394.20)
      $394.20 is over this 3PL's auto_adjust_limit of $200.00.
```

## Design decisions and tradeoffs

- **The policy is data, not code** ([decision 0010](../decisions/0010-permissions.md)). Tiers change by editing a file a non-programmer can read, and each rule says why. The price: a typo in the file is only caught when it loads, so `load_policy` is strict and a test loads the real file.
- **Unknown means forbidden.** A new tool is useless until someone decides its tier, which is the point. A test checks that every tool an agent has is in the policy.
- **Never assume a value is small.** If an action has a limit but its value cannot be worked out, or the 3PL has no limit set, the action is held for a person rather than allowed.
- **"Not switched on" means "ask a person", not "never".** A 3PL that has not enabled an automatic action still gets it proposed and approved by hand. Only `forbidden` means never.
- **A hold is not an error.** The model did nothing wrong by asking, so a held call is not counted towards component 6's "three errors in a row" stop. A blocked call is an error.
- **The tool's own handler is never trusted to check permission.** The check is outside the tool, in one place, for every tool. A tool cannot forget it.
- **Input is checked before permission.** Otherwise a measure would compute a value from unchecked input. The tool system still checks again when it runs the tool, so a tool used without the hook is still protected.
- **A hold pauses the run** (component 9, decision 0013). Approving runs exactly the recorded call and then resumes the run, so the agent sees the outcome; rejecting resumes it with no tools, so it can only write up the outcome.
- **The hook decides whether a tool may run; the tool decides what it may do.** The hook knows the policy and limits; `create_adjustment` itself refuses anything but the exception's own shelf and the latest count's difference, and the `dockhand_actor` database user can only touch two tables and one column. Three separate locks.

## In short

Before any tool runs, the harness checks it against a policy file that gives every tool one of four tiers (read, act within limits, act with approval, forbidden) and a reason. A 3PL's own settings supply the numbers, such as which actions it has switched on and its dollar limit. The check either allows the call, blocks it, or holds it for a person, and a tool the policy does not list is blocked. The value of an action is worked out by the harness from the database, never taken from the model. Every decision is recorded. The inventory agent is the first to act: a stock correction up to $200 runs on its own, and a bigger one is saved as an approval request. A person approves it later with one command, and the harness then runs exactly the recorded call, checked against the warehouse as it is then.
