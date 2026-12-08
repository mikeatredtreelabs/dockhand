# 7. Hooks and permissions

Code: [`src/dockhand/harness/permissions.py`](../../src/dockhand/harness/permissions.py), called by the loop in [`loop.py`](../../src/dockhand/harness/loop.py). The policy: [`policies/default.toml`](../../policies/default.toml). Tests: [`tests/test_permissions.py`](../../tests/test_permissions.py).

## What it does

The model only suggests tool calls. This component is the code that decides, before each tool runs, whether it may: **allow** it, **block** it, or **hold it for a person's approval**. It is where governance is enforced.

Three things are kept apart on purpose:

| Part | What it is | Who owns it | Where it lives |
|---|---|---|---|
| **The policy** | Which tier each tool belongs to, and why | The business | `policies/default.toml` |
| **The settings** | One 3PL's numbers: which actions it has switched on, its dollar limits | Each 3PL | `Settings` (a database table from PR 2) |
| **The hook** | The code that checks every call against both | The harness | `permissions.py` |

So a 3PL can lower its limit, or the business can move a tool to a stricter tier, without changing code.

This first step adds the policy file and the hook with **every current tool as `read`**. All three agents still only read, so nothing they do changes; what changes is that every call now passes a check, and every decision is recorded. The first tools that change the warehouse (the inventory agent's `request_recount` and `create_adjustment`) come in the next step ([decision 0010](../decisions/0010-permissions.md)).

## How it works

### The four tiers

| Tier | Rule | Today |
|---|---|---|
| `read` | Always allowed, within the run's 3PL and brand | All 7 warehouse tools |
| `act_within_limits` | Runs on its own if the 3PL has switched it on and its value is under the 3PL's limit; otherwise a person must approve it | None yet (`create_adjustment` in PR 2, $200 limit) |
| `act_with_approval` | Never runs on its own; a person must approve it | None yet |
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
   - **Hold:** the tool does not run. The model gets a normal (not error) result saying a person's approval is needed and to include the action in its proposal. From PR 2, the hook hands the call to an approval queue instead and tells the model the request number.
5. **Every decision is kept** in `RunResult.decisions`: the tool, the outcome, the rule matched, the reason, the value if measured, and whether the tool ran or failed. From component 8 these go into the event stream and the audit trail.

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

### Every run has a policy

`run_agent` takes a `permissions` hook. If none is given, it loads the default policy. There is no way to run an agent without a policy, so a forgotten argument cannot switch governance off. The agents create the hook in `agents/common.py` and print its decisions at the end of a run:

```
Permission decisions (policy file, component 7):
   get_count_history: allow (get_count_history: read) - ran
   get_inventory: allow (get_inventory: read) - ran
   get_brand_rules: allow (get_brand_rules: read) - ran
```

## Design decisions and tradeoffs

- **The policy is data, not code** ([decision 0010](../decisions/0010-permissions.md)). Tiers change by editing a file a non-programmer can read, and each rule says why. The price: a typo in the file is only caught when it loads, so `load_policy` is strict and a test loads the real file.
- **Unknown means forbidden.** A new tool is useless until someone decides its tier, which is the point. A test checks that every tool an agent has is in the policy.
- **Never assume a value is small.** If an action has a limit but its value cannot be worked out, or the 3PL has no limit set, the action is held for a person rather than allowed.
- **"Not switched on" means "ask a person", not "never".** A 3PL that has not enabled an automatic action still gets it proposed and approved by hand. Only `forbidden` means never.
- **A hold is not an error.** The model did nothing wrong by asking, so a held call is not counted towards component 6's "three errors in a row" stop. A blocked call is an error.
- **The tool's own handler is never trusted to check permission.** The check is outside the tool, in one place, for every tool. A tool cannot forget it.
- **Input is checked before permission.** Otherwise a measure would compute a value from unchecked input. The tool system still checks again when it runs the tool, so a tool used without the hook is still protected.
- **Approvals wait for component 9 to resume a run.** Until runs can be saved and resumed, a held action ends up in the proposal; from PR 2 it is also recorded as an approval request, and approving it runs exactly the recorded action.

## In short

Before any tool runs, the harness checks it against a policy file that gives every tool one of four tiers (read, act within limits, act with approval, forbidden) and a reason. A 3PL's own settings supply the numbers, such as which actions it has switched on and its dollar limit. The check either allows the call, blocks it, or holds it for a person, and a tool the policy does not list is blocked. The value of an action is worked out by the harness from the database, never taken from the model. Every decision is recorded. For now every tool only reads, so the agents behave as before; the first tools that change the warehouse come next.
