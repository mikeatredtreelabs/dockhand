# 0023: Tenant admin

- **Status:** Accepted
- **Date:** 2026-12-09

## Context

Phase 5 step 4 is tenant admin (decision 0019): each 3PL manages its own users, roles, approval limit, enabled agent actions and monthly AI budget. Until now users were added only from the command line by the developer, and the agents' settings were set in SQL. Decision 0015 left open whether a 3PL may let routine brand replies send without approval.

## Options considered

| Question | Options | Choice |
|---|---|---|
| How a new user gets in | A temporary password shown once to the admin; an invitation email with a link; the admin sets the password | **Temporary password**, which the user must replace at first sign-in. No mail service yet; the admin never knows the user's real password |
| Auto-sending routine brand replies | Not yet; a switch per 3PL now | **Not yet.** Every reply still waits for a person (decision 0015) |
| Limits on what an admin can set | Hard caps in the database; no caps | **Caps:** monthly AI budget at most $25, a run at most $1 and 10 turns (step 4b) |
| Size | One pull request; two (4a users, roles and the change log; 4b agent actions, approval limit, AI budget) | **Two** |

Made while building 4a, without needing a decision:

- **An admin desk.** A new database user, `dockhand_admin`, scoped per request to the admin's 3PL and their own user number. Its policies let it read and add only its own 3PL's users, add them only with `must_change_password` set, change only other people, and give a brand only from its own 3PL (`tenancy.brand_belongs`, in the schema no reset drops). It never reads password hashes.
- **No self-changes,** so a 3PL can never lose its last admin.
- **A forced change gate** in `requires(...)`: while `must_change_password` is set, every route that needs a permission answers 403; `/api/me` and `/api/auth/change-password` still work.
- **Sessions end on a password change** through a counter, `users.password_version`, copied into each session at sign-in. The first version compared times (session opened after the password was set); tests failed now and then because the database container's clock stepped back a fraction of a second, ending brand-new sessions. A counter can't go backwards.
- **An append-only change log,** `accounts.admin_changes` (ADM- numbers), written in the same transaction as each change, with values as words and never a password. Step 4b logs settings changes in it too.
- **An email has one login across Dockhand.** A clash answers 409, which tells an admin the address is used somewhere; no other data.

Decided for 4b:

| Question | Options | Choice |
|---|---|---|
| Highest approval limit | $1,000; $500; no cap | **$1,000.** Anything bigger always needs a person |
| A monthly budget below this month's spending | Allow it; refuse it | **Allow it,** with a warning: new runs stop before calling the model until next month |

Made while building 4b, without needing a decision:

- **Four switchable actions:** request a recount, adjust stock, record damage, escalate. Off means a person approves each request (the permission hook's existing rule). The supervisor's routing tools are not switchable: holding a routing step would stall every message.
- **Caps as CHECK constraints** on `ai_budgets` (month at most $25, run at most $1 and 10 turns) and `action_limits` (at most $1,000), so every connection is held to them.
- **The admin desk** reads and changes only its own 3PL's settings: the four actions (named in the policy, matched by a test to the code's list), the `auto_adjust_limit`, and three budget columns. The recorder keeps reading every 3PL's settings for the harness.
- **Settings changes go into the same change log** as user changes.

## Consequences

- Admins add and manage their users without the developer. The command line (`python -m dockhand.accounts add`) still works, for setup.
- Every user and settings change is recorded, by whom and when.
- A 3PL tunes its own agents without the developer, and can never set a budget or limit above the caps.
- An admin passes the temporary password on by hand. An invitation email can replace it when Dockhand sends email.
- Not yet: deleting a user for good, password reset by email, two-factor sign-in.
