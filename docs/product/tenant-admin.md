# Tenant admin

## What it does

Each 3PL's admins run their own logins from the console's **Admin** page, without asking Dockhand:

- **Add a user** with a name, email and role. A brand user also gets one of the 3PL's brands. Dockhand makes a random **temporary password**, shows it to the admin once, and the new user must choose their own at their first sign-in.
- **Change someone's role** (and brand). It applies on their next click, with no need to sign in again.
- **Turn a login off or back on.** Off ends every session at once.
- **Issue a new temporary password** to someone who forgot theirs. Their sessions end, and they choose a new one at the next sign-in.
- **See the change log:** every change, who made it, from what, to what and when.

An admin can't change their own login, so a 3PL always keeps at least one admin. Anyone signed in can change their own password at `/change-password`.

The same page holds the **agent settings** (step 4b):

- **Actions agents take on their own:** request a recount, adjust stock, record damaged goods, escalate to a person. Each is on or off. Off doesn't forbid the action: every request for it waits for a person's approval.
- **Approval limit:** a stock adjustment or damage record worth more than this waits for a person. At most $1,000 ($200 for the demo).
- **AI budget:** the month's dollars (at most $25), and the most one run may cost (at most $1) and how many turns it may take (at most 10).

Phase 5 step 4 (decision 0023): 4a users, 4b agent settings.

## How it works

### Adding a user

```mermaid
sequenceDiagram
    participant R as Rosa (admin)
    participant A as FastAPI
    participant D as Admin desk<br/>(dockhand_admin)
    participant N as Nia (new user)
    R->>A: POST /api/admin/users (name, email, role)
    A->>A: role allows manage_tenant?
    A->>D: begin; set dockhand.threepl_id = red-clay,<br/>dockhand.user_number = Rosa's
    D->>D: INSERT user (temporary password's hash,<br/>must_change_password = true)
    D->>D: INSERT change log row
    A-->>R: the temporary password, once
    R-->>N: passes it on privately
    N->>A: sign in with it
    A-->>N: everything but changing it answers 403
    N->>A: POST /api/auth/change-password
    A-->>N: new session; the console opens
```

1. `POST /api/admin/users` needs the `manage_tenant` permission, which only admins have (`accounts/roles.py`).
2. The API connects as **`dockhand_admin`**, the admin desk. As on every desk, the first statement sets `dockhand.threepl_id` from the admin's session; this desk also sets `dockhand.user_number`, the admin's own number.
3. The temporary password is 16 random characters (`secrets.token_urlsafe(12)`, 96 bits). Only its argon2id hash is stored. It is never logged or written to the change log, and the API returns it once.
4. The user row and its change-log row are written in one transaction, so there is never a change without its record.
5. At sign-in, `must_change_password` comes back with the user. While it is set, every route that needs a permission answers `403 Choose a new password first.`, and the web app sends the person to `/change-password`. Changing it needs the temporary password, and the new one must be 12 to 128 characters and different.

### Changing a password ends older sessions

Each user has a `password_version`, a counter that goes up by one whenever the password changes (their own change or an admin's temporary password). Each session records the version it was opened under, and works only while the two match. So a new password signs out every other browser at once. Changing your own password opens a new session for the browser you are using.

It is a counter rather than a time ("sessions opened before the password changed") because a server's clock can step backwards a little, and then a time comparison wrongly ends brand-new sessions. This happened in testing.

### What the database enforces

The admin desk's grants and row-level security policies (`accounts/schema.sql`) hold even if the API's own checks had a bug:

| The admin desk can | It can't |
|---|---|
| Read its own 3PL's users, without password hashes | See another 3PL's users |
| Add a user to its own 3PL, only with `must_change_password` set, and a brand only from its own 3PL | Add a user with a password the admin would know, or to another 3PL |
| Change another user's role, brand, login on or off, and issue a temporary password | Change its own login, or move anyone to another 3PL or its brand |
| Add change-log rows for its own 3PL and read them | Change or delete the log |
| Read its own 3PL's brand names | Read anything else in the warehouse |

Checking "the brand belongs to this 3PL" uses `tenancy.brand_belongs`, a function in the `tenancy` schema, so a warehouse reset (which drops the warehouse tables) can't drop the users table's policy with them.

```mermaid
flowchart LR
    ADMIN["Admin page"] --> API["/api/admin/*<br/>manage_tenant"]
    API --> DESK["dockhand_admin<br/>admin desk"]
    DESK -->|"own 3PL, not self"| U["accounts.users"]
    DESK -->|"append only"| LOG["accounts.admin_changes"]
    DESK -->|"names only"| B["warehouse.brands"]
    AUTH["dockhand_auth<br/>login desk"] -->|"hash, version, flag"| U
    DESK -. "cannot read" .-> H["password hashes, sessions"]
```

### Agent settings

These are the business's numbers for the harness (component 7 and component 5). The harness reads them at the start of every run and never decides them; the page is where the business sets them.

```mermaid
flowchart LR
    PAGE["Admin page<br/>agent settings"] --> API["PATCH /api/admin/agent-settings<br/>manage_tenant"]
    API --> DESK["dockhand_admin"]
    DESK -->|"4 actions only"| AS["dockhand.action_settings"]
    DESK -->|"auto_adjust_limit only<br/>≤ $1,000"| AL["dockhand.action_limits"]
    DESK -->|"month ≤ $25, run ≤ $1,<br/>≤ 10 turns"| B["dockhand.ai_budgets"]
    DESK -->|"same transaction"| LOG["accounts.admin_changes"]
    AS & AL --> HOOK["permission hook<br/>(each run)"]
    B --> BUD["budget checks<br/>(each run)"]
```

1. The page shows the current settings and the caps. Switching an action saves at once; the four numbers save together.
2. The API checks the values and gives a clear message (`422`) for one out of range. Only values that changed are written, each with a change-log row in the same transaction.
3. The database checks again. The caps are CHECK constraints on the tables, so they hold for every connection, setup included. The admin desk's policies limit it to its own 3PL, to the four actions (it can't switch the supervisor's routing tools, since holding a routing step for a person would stall every message) and to the `auto_adjust_limit`. It can change only the monthly budget, the run's dollars and the run's turns: not the token, time or resume limits.
4. The next run reads the new numbers. A run already going keeps the numbers it started with.

Lowering the monthly budget below what's already spent is allowed. The page warns first: new runs then stop before calling the model until next month. A 3PL with no AI budget (the quiet demo 3PL) has no agents running; its admin sees "not set up".

### API

| Endpoint | Returns |
|---|---|
| `GET /api/admin/users` | The 3PL's users (marking you), and its brands |
| `POST /api/admin/users` | The new user and their temporary password; `409` if the email has a login, `422` for a wrong role or brand |
| `PATCH /api/admin/users/{USR-...}` | `role` with `brand_id`, and/or `disabled`; `422` for your own login, `404` for a user not in your 3PL |
| `POST /api/admin/users/{USR-...}/temporary-password` | The user and their new temporary password |
| `GET /api/admin/changes` | The newest 100 changes, of users and settings |
| `GET /api/admin/agent-settings` | The four actions, the approval limit, the budget and the caps; `null` if agents aren't set up |
| `PATCH /api/admin/agent-settings` | Any of `actions` (`{tool: true/false}`), `approval_limit_cents`, `monthly_usd`, `run_max_usd`, `run_max_turns`; `422` over a cap or for another action |
| `POST /api/auth/change-password` | Anyone signed in: `current_password`, `new_password`; a new session cookie |

All need `manage_tenant`, except changing your own password.

## Design decisions and tradeoffs

- **A temporary password, not an invitation email** (decision 0023). Dockhand sends no email yet, so an invitation link would need a mail service (a new library and a secret). The admin passes the password on themselves; it works only until it is changed.
- **No self-changes.** The simplest rule that guarantees a 3PL never loses its last admin. A second admin can change the first.
- **An email has one login across all of Dockhand,** because sign-in is by email alone. So adding an email that another 3PL already uses answers "that email already has a login", which tells an admin that the address is a Dockhand user somewhere. That reveals no data and no tenant, and is the usual tradeoff for email sign-in.
- **The log records values as words** ("viewer", "on", "off"), not as foreign keys, so it stays readable after a user or brand changes, and it never holds a password.
- **Off means "ask a person", not "never".** That is how the permission hook already treats an action a 3PL hasn't switched on, so a 3PL that turns everything off still gets every proposal, just with approval each time.
- **Caps as CHECK constraints, not just in the API.** They are simple to read in the schema and hold whatever connects. The eval and test budgets fit inside them.
- **Only three budget numbers are editable.** Tokens, time and resume limits are technical, and the dollar and turn limits already cap what a run can do.
- **Not yet:** removing a user for good (turning the login off keeps the history linked), password reset by email, and two-factor sign-in.

## In short

A 3PL's admins add, change and turn off their own users on the Admin page, and set what their agents may do on their own, the approval limit and the AI budget, all within caps the database enforces. A new user gets a temporary password, shown once, which they must replace before they can do anything else. Changing a password signs out every other browser. The admin desk is a separate database user that PostgreSQL limits to its own 3PL and to other people's logins, and every change goes into an append-only log in the same transaction.
