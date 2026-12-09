# 0019: Logins, roles and tenant walls

- **Status:** Accepted
- **Date:** 2026-12-09

## Context

Phase 5 turns Dockhand into a website people sign in to. The owner chose to split it into seven steps, one pull request each: logins and tenant walls; operations console; brand portal; tenant admin; sign-up and billing; marketing website; public demo deployment. Hosting, how the public demo reaches the model (the subscription can't serve visitors, decision 0003), and payments are decided at their own step.

Step 1 needs: how people sign in, which roles exist, and how tenant isolation is enforced for the web app. The owner also chose the styling for step 2.

## Options considered

| Question | Options | Choice |
|---|---|---|
| Sign-in | Built by us (email and password, argon2, sessions in PostgreSQL); a hosted provider (Clerk, Auth0); built by us plus two-factor codes | **Built by us** |
| Roles | Four 3PL roles plus a brand user; admin, member and brand user | **Admin, supervisor, account manager, viewer, brand user** |
| Styling (step 2) | Tailwind CSS; Tailwind plus shadcn/ui; plain CSS modules | **Tailwind CSS** |

Made while building, without needing a decision:

- **New library:** `argon2-cffi`, for argon2id password hashing (approved with the choice above). FastAPI and uvicorn were already listed.
- **Accounts schema** (`src/dockhand/accounts/schema.sql`): `users`, `sessions` (SHA-256 fingerprints of random 256-bit tokens, never the token), `login_attempts`. Its own schema, so warehouse and ledger resets keep the users; no foreign keys to the warehouse for the same reason.
- **Two database users for the web app.** `dockhand_auth`, the login desk, reads users and writes sessions and attempts, and can only change a session's `last_seen_at` and `ended_at`. `dockhand_web`, the data desk, reads the warehouse behind row-level security, in read-only transactions, and cannot read the accounts schema.
- **Row-level security** on every warehouse table with `threepl_id`, written out as a list, with a test that none is missed. The `web_tenant_wall` policy uses `web_can_see(threepl_id, brand_id)`, which compares with `dockhand.threepl_id` and `dockhand.brand_id`, set by `set_config(..., true)` at the start of each request's transaction. `*` means every brand; brand ids are restricted to lowercase letters, digits and dashes so none can be `*`. A missing value matches nothing. Agent users get a `harness_scoped` policy that sees every row, so agents behave as before.
- **Session rules:** 12 hours at most, 2 hours idle, ended at sign-out or when the user is disabled. Lockout: 5 wrong passwords for one email in 15 minutes. Passwords 12 to 128 characters.
- **Cookie and requests:** `HttpOnly`, `Secure` (unless `COOKIE_SECURE=false` locally), `SameSite=Strict`. Every non-GET request needs `X-Requested-With: dockhand` (cross-site request forgery). Responses carry `nosniff`, `X-Frame-Options: DENY`, `no-referrer` and `no-store`.
- **A second demo 3PL**, Harbor Point Logistics, with one brand, two products, stock and a rate card. It is loaded with the warehouse but the simulator and agents ignore it; the simulator's shelf count and the warehouse status now filter by Red Clay.
- **Demo users** share one password from `DEMO_USER_PASSWORD` in `.env`, never in code.
- **The existing demo database** was migrated in place (the check on brand ids, the web user, the policies, Harbor Point) instead of being reset, so its history stays. A reset gets the same result from the schema files.

## Decision

Dockhand runs its own sign-in: argon2id password hashes, server-side sessions with fingerprinted tokens, and five roles listed in one file with deny-by-default. The web app reads data as a separate, read-only database user whose every transaction is scoped to the signed-in user's 3PL and brand, and PostgreSQL row-level security enforces that scope as a second wall behind the queries' own filters.

## Consequences

- A bug in a page or query cannot show another 3PL's or brand's rows to the web app; tests query as `dockhand_web` with no filter at all to prove it.
- Password resets, email verification and two-factor sign-in are not built; they need an email service and come later.
- `dockhand_web` can read only `threepls`, `brands`, `products`, `inventory` and `exceptions`. Each later step grants what its pages need, and walls Dockhand's own tables (runs, approvals, events, checkpoints) before the web user may read them.
- Agent connections still see every row and rely on the harness's run scope; putting them behind row-level security too is a later hardening step.
- No connection pool and no per-IP rate limit yet; both come with hosting.
