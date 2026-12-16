# Live demo and hosting

## What it does

The live demo lets anyone look around Dockhand without asking first. On the website's `/demo` page a visitor picks a role (a warehouse supervisor or an admin at Red Clay Fulfillment, or the Kettle Ridge Coffee brand) and is signed in with one click. They see real agent work recorded on the simulated warehouse: the exceptions queue, an action waiting for approval, every run's audit trail, the dashboard, briefings, the brand portal with answered questions, the admin and billing pages.

It is **read-only**. Approving, rejecting, asking a question, changing settings and choosing a plan are all refused. Live agents call an AI model for every visitor, and the owner's subscription can't serve the public (decision 0003), so the demo shows runs recorded in advance instead. To see agents work their own exceptions, visitors request a demo.

This is Phase 5 step 7 (decision 0026). The demo is hosted on Vercel, with the database on Neon: the website is at https://dockhand-nu.vercel.app (live demo at `/demo`), the backend at https://dockhand-api.vercel.app.

## How it works

```mermaid
flowchart LR
    V["Visitor's browser"] --> W["Website and console<br/>Vercel project 1: web/<br/>Next.js"]
    W -- "/api/* passed through" --> A["Backend<br/>Vercel project 2: repo root<br/>FastAPI, DEMO_MODE=true"]
    A -- "6 database users,<br/>3 of them read-only" --> D[("Neon PostgreSQL<br/>snapshot of the demo warehouse")]
    L["Owner's machine"] -- "python -m dockhand.hosting<br/>roles, load" --> D
```

### Hosting

- **Two Vercel projects from one repository.** The website, console and portal (the Next.js app in `web/`) are one project. The FastAPI backend is the other, deployed from the repository root: `[tool.vercel] entrypoint = "index:app"` in `pyproject.toml` names `index.py`, a three-line file that adds `src/` to the import path and hands Vercel the real app. The browser only ever talks to the website. Next.js passes `/api/...` through to the backend's address (`API_URL`), so the session cookie stays on one site as before.
- **`.vercelignore`** keeps the backend's upload to the Python code: no `web/`, tests, docs, `.env` files, and never `private/`.
- **The database is Neon,** from the Vercel Marketplace: PostgreSQL 17 with pgvector and row-level security, like the local one. The backend uses Neon's direct connection, because Dockhand's connections set options when they open, which the pooled connection doesn't allow.
- **No agents, worker or simulator run in the demo.** Nothing calls the model, so the demo costs nothing per visitor. The warehouse is frozen at the moment of the snapshot.

### Setting up the hosted database

`python -m dockhand.hosting` (`src/dockhand/hosting/__main__.py`) reads `HOSTED_OWNER_URL` (the database owner's connection, kept in `.env`):

1. `roles` creates Dockhand's database users with new random passwords and writes the web app's six connection strings to `.env.hosted` (git-ignored), to copy into Vercel. The desks that write locally (decisions, questions, admin) are set to read-only transactions. The agent, actor and recorder users exist only so the copied grants and policies can name them; they cannot log in.
2. `mcp-tables` adds only the MCP server's tables (tokens, call log, OAuth; `accounts/mcp_schema.sql`) and changes no other row, for a database loaded before they existed (decision 0031).
3. `load --replace` drops the hosted schemas and copies a snapshot of the local demo database, through Docker's `pg_dump` and `psql`. Left out: sessions, sign-in attempts, demo requests, saved run conversations (checkpoints), and every MCP token, OAuth connection and logged call. Every login's password is replaced with an unknown one, since nobody signs in with a password in the demo.

### Deploying

Both Vercel projects are connected to the GitHub repository, so every merge to `main` deploys both: the backend builds from the repository root, the website from `web/` (the project's root folder setting). A `vercel.json` in each folder (`ignoreCommand`) skips the build for any other branch, because only production has the database settings; a pull request gets no preview deployment. The website has its own `web/.vercelignore`: without it Vercel applies the root one, which leaves out `web/` to keep the backend's upload small, and the website build finds no app. To deploy by hand, use the Redeploy button on the Vercel dashboard, or from a signed-in command line (`npx vercel@68.9.0 deploy --prod`) in the repository root for the backend. Backend settings: the six connection strings from `.env.hosted` (`AUTH_`, `WEB_`, `APPROVER_`, `PORTAL_`, `ADMIN_` and `REQUEST_DESK_DATABASE_URL`, as sensitive variables) and `DEMO_MODE=true`; for the MCP server and OAuth, `MCP_URL` (the backend's address plus `/mcp`), `WEB_URL` (the website's address) and `MCP_ALLOWED_HOSTS` (the backend's host name). Website setting: `API_URL`, the backend's address. To refresh the demo, record new runs locally, then run `python -m dockhand.hosting load --replace`; no redeploy is needed.

### Demo mode

The backend runs with `DEMO_MODE=true` (`Settings.demo_mode`). Then:

1. **Entering.** `GET /api/demo` says whether demo mode is on. `POST /api/demo/enter` with `role` `supervisor`, `admin` or `brand` opens a session for that role's demo login (`api/demo.py`, `accounts/store.open_demo_session`). The visitor chooses only the role; the email comes from a fixed list in the code. At most 300 demo sessions an hour from everyone together, so a script can't fill the sessions table. With demo mode off, the endpoint answers 404.
2. **Refusing changes.** A check that runs before every route (`protect` in `api/main.py`) refuses every request that would change something with 403, "This is a read-only demo, so nothing can be changed here." Only three are let through: entering the demo, signing out, and the website's "request a demo" form. Password sign-in is refused too. A test walks every write route the API publishes, so a route added later can't slip past.
3. **A second wall in the database.** On the hosted database the approver, portal and admin users are set to read-only transactions, so even a request that got past the API couldn't change anything.
4. **The MCP server** (decision 0031). `/mcp` is on, and takes only OAuth keys: a visitor can connect Claude by pasting the address, and the Allow page (`/connect`) offers the three demo roles instead of a password (`POST /api/oauth/demo-allow`, also let through by the check above). OAuth's own addresses (`/register`, `/token`, `/revoke`) are called by apps, not browsers, and work in demo mode; the login desk, which writes on the hosted database, keeps the connections. The app reads invented data, changes nothing and stays within the call limits. Personal access tokens and the Tokens pages are off.
5. **Telling the visitor.** `/api/me` includes `demo_mode`. The console and portal show a banner saying the demo is read-only, with a link to switch role. Signing out returns to `/demo`.

```mermaid
sequenceDiagram
    participant V as Visitor
    participant A as Backend (demo mode)
    participant D as Neon
    V->>A: POST /api/demo/enter {role: "supervisor"}
    A->>D: fewer than 300 demo sessions this hour?
    A->>D: open a session for supervisor@redclay.example
    A-->>V: session cookie
    V->>A: GET /api/console/approvals
    A-->>V: the recorded approvals
    V->>A: POST .../APR-000004/decision
    A-->>V: 403 read-only demo
```

## Design decisions and tradeoffs

- **Look, don't act** (the owner's choice). No model calls means no API key, no cost per visitor and nothing a visitor can break. The price is that the demo is a snapshot: a held action stays held forever.
- **One-click roles** (the owner's choice) instead of a published password. The visitor never sees or types a credential, and password sign-in is off in the demo.
- **Neon** (the owner's choice), plain PostgreSQL through the Vercel Marketplace, so the same schema, policies and users work unchanged.
- **Two Vercel projects, not Vercel Services.** Services (one project with a frontend and a backend) is in beta; two projects is the documented way to deploy a repository with two apps.
- **The whole backend is deployed,** including the embedding library the API never imports. It fits within Vercel's 500 MB limit for Python functions, and splitting the dependencies would complicate local development.

## In short

The live demo is the real console and portal, hosted on Vercel with a Neon database holding a snapshot of the simulated warehouse. A visitor picks a role and is signed in with one click. Every change is refused twice: by the backend, which lets through only entering, signing out and demo requests, and by the database, where the writing desks are read-only. No model runs, so the demo costs nothing per visitor.
