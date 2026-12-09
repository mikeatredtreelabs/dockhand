# Accounts and tenancy

## What it does

People sign in to Dockhand with an email and a password. Each person belongs to one 3PL (the tenant) and has one role. A brand user also belongs to one brand of that 3PL (the sub-tenant). Whatever page or API call they use, they see only their own 3PL's data, and a brand user only their own brand's.

Two separate things decide what someone can do:

- **Their role** decides *what kind* of thing they may do: look, approve, administer (`src/dockhand/accounts/roles.py`).
- **Their 3PL and brand** decide *which rows* they see. PostgreSQL enforces this itself with row-level security, so a bug in a page or query still cannot show another tenant's rows.

This is step 1 of Phase 5. The operations console (step 2), brand portal (step 3) and tenant admin (step 4, [tenant-admin.md](tenant-admin.md)) are built on it.

## How it works

### Roles

| Role | Who | May |
|---|---|---|
| `admin` | The 3PL's owner or operations lead | Everything, including users, limits and the AI budget (tenant admin, step 4) |
| `supervisor` | Warehouse supervisors, inventory leads | The console; approve or reject held agent actions |
| `account_manager` | Account managers, billing staff | The console; approve brand replies and credits |
| `viewer` | Anyone who only needs to look | The console, read only |
| `brand_user` | A brand's own staff | The brand portal, for their brand only |

Permissions are listed per role in `roles.py`. Anything not listed is refused, like a tool missing from the policy file.

### Signing in

1. The browser sends the email and password to `POST /api/auth/sign-in`.
2. The API connects as **`dockhand_auth`**, the only database user that can read password hashes. If that email had 5 wrong passwords in the last 15 minutes, the request is refused with `429`. Emails with no account count too, so the lockout doesn't reveal which emails exist.
3. The password is checked against its **argon2id hash**. A hash is a one-way scramble that is slow to compute on purpose, with its own random salt, so a stolen table is very expensive to guess through. If there's no such account, a dummy hash is checked anyway, so a wrong email takes as long as a wrong password.
4. Every attempt is recorded in `accounts.login_attempts`. On success, a random 256-bit token is created. The browser gets the token in a cookie; the database stores only its SHA-256 fingerprint, so someone who reads `accounts.sessions` can't use the sessions.
5. The cookie is `HttpOnly` (page scripts can't read it), `Secure` (HTTPS only, unless `COOKIE_SECURE=false` for local http) and `SameSite=Strict` (other websites can't make the browser send it).

A session ends 12 hours after sign-in, after 2 hours unused, when the person signs out, as soon as their user is disabled, or when their password changes (each session records the user's `password_version`; see [tenant-admin.md](tenant-admin.md)). Someone given a temporary password by an admin must choose their own before anything else works.

### Each request

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as FastAPI
    participant L as Login desk<br/>(dockhand_auth)
    participant D as Data desk<br/>(dockhand_web)
    participant P as PostgreSQL<br/>row-level security
    B->>A: GET /api/inventory + session cookie
    A->>L: whose session is this?
    L-->>A: Rosa, admin, red-clay, all brands
    A->>A: role allows view_warehouse?
    A->>D: begin; set dockhand.threepl_id = red-clay,<br/>dockhand.brand_id = * (this transaction only)
    D->>P: SELECT ... WHERE threepl_id = red-clay
    P-->>D: only rows where web_can_see(threepl_id, brand_id)
    D-->>A: Red Clay's shelves
    A-->>B: JSON
```

1. The session cookie is looked up by the login desk, which returns the user.
2. The route's permission is checked against the role (`requires(...)` in `api/auth.py`); `403` if the role doesn't have it.
3. Data is read as **`dockhand_web`**, in a read-only transaction. The first statement sets `dockhand.threepl_id` to the user's 3PL and `dockhand.brand_id` to their brand, or `*` for the 3PL's staff. The values come from the session, never from the request. They last only until the transaction ends.
4. Every warehouse table with a `threepl_id` has row-level security. The `web_tenant_wall` policy lets `dockhand_web` see a row only if `tenancy.web_can_see(threepl_id, brand_id)` is true for the values set in step 3. The function lives in its own `tenancy` schema, which no reset drops (decision 0020). A value that was never set matches nothing, so a forgotten scope returns no rows rather than every row.
5. The query also filters by 3PL and brand in its own `WHERE` clause. That's two walls: a bug has to get past both.

### The two demo 3PLs

The warehouse now holds a second, quiet 3PL, **Harbor Point Logistics**, with one brand (Tidewater Candle Co.), two products and their stock. The simulator and the agents only work for Red Clay. Harbor Point exists so the demo can show that its admin sees only Tidewater, and Red Clay's staff never see it.

### Commands

```bash
uv run --env-file .env python -m dockhand.accounts --reset   # demo users, password from DEMO_USER_PASSWORD
uv run --env-file .env python -m dockhand.accounts           # list users
uv run --env-file .env python -m dockhand.accounts add EMAIL --name NAME --threepl ID --role ROLE [--brand ID]
uv run --env-file .env python -m dockhand.accounts disable EMAIL
uv run --env-file .env uvicorn dockhand.api.main:app --reload
```

Demo users: `admin@`, `supervisor@`, `accounts@` and `viewer@redclay.example`; `kettle-ridge@`, `switchgrass@` and `barkwell@brands.example`; `admin@harborpoint.example`. They share one password from `DEMO_USER_PASSWORD` in `.env`, which is never committed.

### API so far

| Endpoint | Who | Returns |
|---|---|---|
| `POST /api/auth/sign-in` | Anyone | The user and their permissions; sets the session cookie |
| `POST /api/auth/sign-out` | Signed in | Ends the session |
| `GET /api/me` | Signed in | The user, their permissions, and whether they must choose a new password |
| `POST /api/auth/change-password` | Signed in | Replaces their password; every other session ends |
| `GET /api/brands` | `view_warehouse` | The brands they can see |
| `GET /api/inventory` | `view_warehouse` | Shelves and quantities |
| `GET /api/exceptions?status=open` | `view_warehouse` | Exceptions (number, brand, type, status, time) |

Every request that changes something (`POST` and the like) must carry `X-Requested-With: dockhand`, or it gets `403`. Another website can't add that header without our permission, which the API never gives. That blocks cross-site request forgery: a page elsewhere tricking a signed-in browser into acting.

```mermaid
flowchart LR
    subgraph accounts["accounts schema"]
        U["users"] --- S["sessions<br/>(token fingerprints)"]
        LA["login_attempts"]
    end
    subgraph warehouse["warehouse schema"]
        T["every table with threepl_id<br/>row-level security"]
    end
    AUTH["dockhand_auth<br/>login desk"] --> accounts
    WEB["dockhand_web<br/>data desk, read only"] -->|"web_tenant_wall"| T
    AG["dockhand_agent / dockhand_actor"] -->|"harness_scoped (all rows)"| T
    AUTH -. "cannot read" .-> warehouse
    WEB -. "cannot read" .-> accounts
```

## Design decisions and tradeoffs

- **Built by us, not a hosted login provider** (decision 0019). Every line is visible, and user data stays in our database next to the tenant walls. The cost is that password resets, two-factor sign-in and email verification are ours to build later.
- **Two database users for the web app.** If the data side had a bug that ran arbitrary queries, it still couldn't read password hashes or sessions. The login side can't read warehouse data.
- **Accounts in their own schema, without foreign keys to the warehouse.** Resetting the warehouse drops and recreates its tables, which would drop the keys and the users with them. `add_user` checks that the 3PL and brand exist instead.
- **A `*` value for "all brands", not an empty one.** Brand ids may only contain lowercase letters, digits and dashes (a check on `brands.id`), so no brand can be called `*`. A missing or empty value matches nothing, so a mistake fails closed.
- **Agents are not yet behind the wall.** `dockhand_agent` and `dockhand_actor` have a `harness_scoped` policy that shows every row: the harness gives each run its scope and every tool filters by it (security layer 2). Giving agent connections their own row-level scope is a later hardening step.
- **Only what the pages show is granted to `dockhand_web`.** Each step adds the grants its pages need. Step 2a added Dockhand's run ledger, events and approval tables, each behind its own wall ([operations-console.md](operations-console.md)). Line tables (`order_lines`, `invoice_lines`...) get their walls when a page needs them.
- **One connection per request, no pool yet.** Simple and enough for the demo; a connection pool (a new library) can come with hosting.
- **No per-IP rate limit yet.** The per-email lockout slows guessing one account; a hosting platform's firewall or a limiter can cover many accounts from one address.

## In short

People sign in with an email and a password, hashed with argon2id. The browser holds a random session token in a locked-down cookie, and the database keeps only its fingerprint. A role decides what someone may do. Their 3PL and brand decide which rows they see, and PostgreSQL enforces that itself: every request sets the user's scope for its own transaction, and row-level security hides everything else, even if a query forgets to filter. A second, quiet 3PL in the demo proves the wall holds.
