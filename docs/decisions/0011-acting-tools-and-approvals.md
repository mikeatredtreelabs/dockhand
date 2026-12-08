# 0011: Acting tools and approvals (component 7, step 2)

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

Decision 0010 settled the shape of component 7: the inventory agent's `request_recount` and `create_adjustment` as the first acting tools, a $200 automatic limit for the demo 3PL, a `dockhand_actor` database user, and approvals that end the run and later run exactly the recorded call. Building it raised three more questions, and a few smaller choices.

## Options considered

| Question | Options | Choice |
|---|---|---|
| Tie an adjustment to the exception being worked? | No: any shelf of the run's brand, capped only by the $200 limit; yes: only the exception's shelf, and only by the difference its latest count found | **Yes.** A narrow form of the "self-verification" gap in `AGENTS.md`: the harness checks the action against the evidence before it runs |
| What happens to a recount request? | Just record it for a person; the simulator carries it out | **The simulator carries it out** on its next step, so the demo shows the full loop: recount, then adjust |
| The eval budget had $0.23 left for December, and one inventory eval run costs about $1 | Wait for January; raise it | **Raise December's eval budget to $7** (a data change in the eval database), back to $5 in January |

Smaller choices, made while building:

- **Settings in two tables**, `dockhand.action_settings` (which tools are on) and `dockhand.action_limits` (each named limit in cents), because the policy file names the limit a tool uses and the 3PL sets its number.
- **Three append-only approval tables:** requests, decisions (one per request, enforced by the primary key) and outcomes. The decision is recorded before the call runs; the outcome is added after, so nothing is ever edited.
- **The run's scope carries the exception and, when approving, the approval number**, set by the harness, so a tool can tie its action to the exception and record the approval it ran under. Neither can be supplied by the model.
- **Stale approvals:** approving runs the tool's own checks against the warehouse as it is then. If a newer count has come in, or the count was applied already, the tool refuses and changes nothing.
- **Exceptions stay open** after an adjustment: the actor user cannot change them, and closing them stays with a person until the operations console.
- **Recounts in the simulator** repeat the difference of the shelf's latest count; one in four finds the shelf matches (the first count was wrong). The recount has its own random generator, so the other events a seed produces are unchanged.

## Decision

The choices above, approved by Mike on 2026-12-08.

## Consequences

- The inventory agent changes the warehouse: small corrections on its own, large ones after a person approves. Its evals now also check what it did, from the database: 7 of 7, 51 of 51 checks, $1.20 (was 27 checks, $0.92).
- An acting run uses all 5 of the run's turns, and about $0.16 to $0.19 of its $0.20 limit (decision 0005). There is no room for an extra lookup before acting. If that starts failing, the run limits need a decision.
- Who may approve is not checked until sign-in and roles (Phase 5); the name is recorded as typed.
- The eval database's budget must be set back to $5 in January: `UPDATE dockhand.ai_budgets SET monthly_usd = 5.00` on `dockhand_eval`, as the development user.
- Setting up a fresh demo now includes `python -m dockhand.approvals --reset`, after `python -m dockhand.runs --reset` (which recreates the schema the approval tables live in).
