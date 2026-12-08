# 0010: Permissions (component 7)

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

Component 7 checks every tool call before it runs and allows it, blocks it, or holds it for a person (`AGENTS.md`, governance model). Until now every agent tool only read data. Phase 3 adds the first tools that change the warehouse. Several choices were needed: the policy file's format, which tools act first, how approvals work before runs can be paused and resumed (component 9, Phase 4), the demo's automatic limit, how acting tools reach the database, and how to split the work.

## Options considered

| Question | Options | Choice |
|---|---|---|
| Policy file format | YAML (needs a new library); TOML (Python's built-in `tomllib`); a Python module (then the policy is code) | **TOML**, `policies/default.toml` |
| First acting tools | None yet; the inventory agent's `request_recount` and `create_adjustment`; tools for every agent | **The inventory agent's two**: one small, one with a dollar value, which shows both "within limits" and "with approval" |
| Approvals before component 9 | Wait for Phase 4; pause inside the run (the run would have to stay alive for hours); end the run "awaiting approval" and run the recorded action when approved | **End the run awaiting approval.** Approving runs exactly the recorded action, with the same checks. True resume comes with component 9 |
| Automatic adjustment limit for the demo 3PL | $0 (everything approved); $200; higher | **$200**, matching the demo procedure, where an inventory lead may approve up to $200. It is the value of the stock being corrected (quantity times cost), not money spent |
| How acting tools write | The agent user gets write access; a new user | **A new `dockhand_actor` user** that can only add rows to `adjustments` and `recount_requests` and change `inventory.on_hand`. `dockhand_agent` stays read-only |
| Pieces of work | One change; two | **Two.** PR 1: the policy file and hook, every current tool `read`, no change in behaviour. PR 2: the acting tools, a settings table, append-only approval requests and decisions with a `python -m dockhand.approvals` command, and the inventory agent's instructions and evals |

## Decision

All six choices above, approved by Mike on 2026-12-08.

## Consequences

- Every tool call now passes the hook, and every run records its permission decisions.
- A tool missing from the policy cannot run, so every new tool needs a policy entry (a test checks this).
- Dollar limits and enabled actions are per-3PL settings, so Phase 5's per-tenant policies build on the same file and code.
- Until component 9, an approved action runs on its own after the run ended; the agent does not see the outcome. Phase 4 replaces this with a real resume.
- PR 2 adds a database user, a settings table and two approval tables, and changes the inventory agent's evals.
