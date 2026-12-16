# MCP server

## What it does

Dockhand's MCP server lets a person look things up in Dockhand from their own AI assistant, such as Claude Code, by asking in plain words: "what's the status of ORD-000123?", "what's waiting for approval?", "how much House Blend do we have?". The assistant gets exactly the access the person has on the website, and nothing can be changed.

MCP (the Model Context Protocol) is a standard way for AI assistants to discover and call another system's tools. It has three roles:

| Role | What it is | Here |
|---|---|---|
| Host | The AI app the person types into. It sends the question and the tool list to its model, passes the tool the model picks to the right server, and sends the result back | Claude Code (or a 3PL's own app) |
| Client | The part inside the host that connects to one server: asks it for its tools when it connects, and forwards tool calls to it | Built into Claude Code |
| Server | The program that offers the tools | This: `/mcp` on Dockhand's API |

Decision 0030 records the choices. Code: `src/dockhand/mcp/` (the server), `src/dockhand/services/` (the shared service layer), `src/dockhand/accounts/tokens.py` (access tokens and the call log).

## How it works

### The tools

Six tools, all read only. Each has a description the assistant's model reads to decide when to use it, and input rules (a number must look like `ORD-000123`) checked before anything runs.

| Tool | Returns | Who may use it |
|---|---|---|
| `list_open_exceptions` | Open exceptions, newest 50, with how many there are in all; for staff also whether an agent worked it and whether it waits for a person | Everyone (`view_warehouse`); a brand user sees their brand's |
| `get_exception` | One exception: what the warehouse recorded, each agent run, the proposed resolution, approval requests | Staff (`view_console`) |
| `list_waiting_approvals` | Actions waiting for a person: tool, input, amount, why it was held, whether your role may decide it | Staff (`view_console`) |
| `get_order` | One order: status, lines, carrier, tracking, delivery; never the customer's name | Everyone; a brand user only their brand's |
| `get_stock` | Stock by product and shelf, for one SKU or all, up to 200 rows | Everyone; a brand user only their brand's |
| `get_invoice` | One invoice: lines, credits, total, in cents | Everyone; a brand user only their brand's |

Deciding an approval stays on the website: the MCP server changes nothing.

### One question, start to finish

```mermaid
sequenceDiagram
    participant P as Person
    participant H as Claude Code (host + MCP client)
    participant C as Claude (model)
    participant E as /mcp (mcp/endpoint.py)
    participant T as Tool (mcp/server.py)
    participant S as Service layer + store
    participant D as PostgreSQL

    Note over H,E: When Claude Code starts
    H->>E: tools/list (with the token)
    E->>H: six tools, with descriptions and input rules

    P->>H: "status of ORD-000123?"
    H->>C: question + tool list
    C->>H: call get_order("ORD-000123")
    H->>E: tools/call get_order (Bearer token)
    E->>E: no Origin header, known Host, token valid?
    E->>T: run get_order as this person
    T->>T: calls left on this token? role allows view_warehouse?
    T->>S: find_order(conn, person, number)
    S->>D: SELECT ... as dockhand_web, scoped to the person's 3PL and brand
    D->>S: the order (row-level security applies)
    S->>T: Order
    T->>D: log the call (accounts.mcp_calls, as dockhand_auth)
    T->>H: the order as JSON
    H->>C: the order
    C->>H: "Shipped yesterday with UPS, tracking ..."
    H->>P: the answer
```

Step by step:

1. **The person gets a token** on the Tokens page (below), or the owner makes one from the command line (`python -m dockhand.accounts token create EMAIL --label "my laptop"`). Either way the token (it starts with `dh_pat_`) is shown once and only its fingerprint is stored.
2. **Claude Code connects.** It sends the token with every request as `Authorization: Bearer ...`, and starts by asking for the tool list.
3. **The endpoint checks the request** (`mcp/endpoint.py`): refused with 404 in the live demo; 403 if it has an `Origin` header (only browsers send one, and no web page may call the server); 421 if the `Host` is not one the server answers to (`MCP_ALLOWED_HOSTS`, local names by default); 401 unless the token is valid, unexpired, not revoked, its user active and its password unchanged since the token was made. The session cookie is ignored.
4. **The MCP library reads the message** and runs the tool. It is stateless: each request stands alone.
5. **The tool checks the token's call limits** (decision 0031): at most 30 calls a minute and 500 a day per token, counted from the call log. Over a limit the call is refused with "try again in about N seconds" and logged as `limited`.
6. **The tool checks the person's role** exactly as the website does (`accounts/roles.py`), and refuses anyone still on a temporary password.
7. **The tool reads through the service layer** on a connection scoped to the person's 3PL and brand, as `dockhand_web`: the query filters by 3PL and brand, and row-level security filters again.
8. **The call is logged** in `accounts.mcp_calls`: person, token number, tool, inputs, outcome (`ok`, `not_found`, `refused`, `limited`, `error`), never the token. If the log cannot be written, the call fails.

### The service layer

The website's API and the MCP server are two front doors to the same code. Turning rows into an answer (an exception's state, an order with its lines, an invoice with its credits) lives once in `src/dockhand/services/`, and both call it:

```mermaid
flowchart LR
    W[Website] --> A[REST API<br/>src/dockhand/api/]
    H[Claude Code] --> M[MCP server<br/>src/dockhand/mcp/]
    A --> S[Service layer<br/>src/dockhand/services/]
    M --> S
    S --> ST[Store modules<br/>SQL]
    ST --> D[(PostgreSQL<br/>row-level security)]
```

The agents' tools (`src/dockhand/tools/`) are separate: they act for a 3PL as a whole during an agent run, as `dockhand_agent`. The MCP tools act for one person.

### The Tokens page

Decision 0031. Every signed-in person has a Tokens page: `/tokens` in the console, `/portal/tokens` in the brand portal (a brand user's token reads only their brand). API in `src/dockhand/api/tokens.py`, rules in `src/dockhand/accounts/tokens.py`, page in `web/components/TokensPanel.tsx`.

```mermaid
sequenceDiagram
    actor P as Person (browser)
    participant A as API /api/tokens
    participant L as Login desk (dockhand_auth)
    actor R as Admin (browser)
    participant D as Admin desk (dockhand_admin)
    P->>A: label, days, password again
    A->>L: wrong passwords lately? password right? fewer than 10 working?
    L-->>A: new token row (fingerprint stored)
    A-->>P: the token, shown once, and the claude mcp add command
    P->>A: revoke TOK-...
    A->>L: revoke, only if it is this person's
    R->>A: /api/admin/tokens, /api/admin/mcp-calls
    A->>D: row-level security: this 3PL only, never a fingerprint
    R->>A: revoke someone's TOK-...
    A->>D: revoke and write the change log
```

1. **Make a token:** a label ("Claude Code on my laptop"), how many days it lasts (30 by default, at most 90), and the person's password again. A session left open on a shared computer, or stolen, is then not enough to make a long-lived key. Wrong passwords count toward the same lockout as signing in (5 in 15 minutes). At most 10 tokens per person may be working at once.
2. **See it once:** the page shows the token and the exact `claude mcp add` command with it filled in (`MCP_URL` sets the address shown), with a Copy button. After "Done" it can never be shown again.
3. **Your tokens:** label, number, when made, last used, and whether it is working, expired or revoked. Revoke stops a token at once.
4. **Admins** also see every token of their 3PL's people, brand users included, and can revoke any of them (logged in the Admin page's change log as `token`), and see the latest 100 assistant calls: who, which tool, what was asked for, and the outcome.

What enforces it:

- A person's own tokens go through the login desk, and every query names the user number taken from the session, never from the request.
- The admin desk can read and revoke only tokens whose person is in its 3PL, and read only its 3PL's calls (row-level security). It can never read a token's fingerprint (column grants).
- Revoking is for good: a trigger on `accounts.access_tokens` refuses any change to a token once it is revoked, even by the table's owner, and stamps the database's own time.
- The database refuses a token that lasts more than 90 days, whoever makes it.
- The live demo has no Tokens pages: the MCP server is off there (404), so the link is hidden and the token API answers 404.

### Connect Claude Code on your computer

1. Start the database and the API: `docker compose up -d`, then `uv run --env-file .env uvicorn dockhand.api.main:app --port 8000`, and the website (`npm run dev` in `web/`).
2. Sign in, for example as the demo viewer, open **Tokens**, and make a token. (Or from the command line: `uv run --env-file .env python -m dockhand.accounts token create viewer@redclay.example --label "my laptop"`.)
3. Run the `claude mcp add` command the page shows, in your own terminal. Claude Code keeps the token in its own settings file in your home folder (`~/.claude.json`), which is never in a repository. To keep it out of your shell history, put the token in an environment variable first (for example `DOCKHAND_MCP_TOKEN`) and use `--header "Authorization: Bearer $DOCKHAND_MCP_TOKEN"`.
4. Check it: `/mcp` in Claude Code lists `dockhand` as connected. Then ask "what exceptions are open at Red Clay?".
5. When done, revoke the token on the Tokens page (or `python -m dockhand.accounts token revoke TOK-...`). It stops at once.

## Design decisions and tradeoffs

- **Inside the API, not a separate program.** One deployment, and the tools call the service layer directly. A separate MCP program calling the REST API over HTTP is common when another team runs it; here it would add a hop and a second sign-in path.
- **The person's permissions, not the agents'.** The agents' tools can read every 3PL's rows and rely on code for the scope; MCP callers are people, so they get the website's role checks and row-level security.
- **Personal access tokens before OAuth.** Tokens work with Claude Code now. OAuth, where the person clicks connect and signs in to Dockhand in a browser, is what claude.ai and a company's Claude Team or Enterprise account need; it is the next step, not built. The MCP library's own sign-in support expects an OAuth server, so the token check is our own, in `endpoint.py`.
- **Few tools, sharp descriptions.** Models choose worse among many similar tools, and an assistant may have other servers connected (say another system that also has "orders"). Each description says what the data is (a 3PL's warehouse) and what its numbers look like.
- **Local only for now.** `MCP_ALLOWED_HOSTS` defaults to local names, and the live demo answers 404. A hosted MCP server waits for OAuth.
- **Call limits from the log, not a cache service** (decision 0031): no new service, right across restarts and copies of the API; it costs one small indexed count per call.
- **Password again to make a token** (decision 0031), as GitHub asks before making a personal access token. Revoking needs no password: making things safer should be easy.
- **Not yet:** OAuth (decision 0031, next); tokens limited to some tools.

## In short

Dockhand has an MCP server at `/mcp`. A person makes an access token on the Tokens page, adds the server to Claude Code, and then asks questions in plain words; Claude picks one of six read-only tools, and Dockhand answers with exactly what that person could see on the website. The tools share their code with the website (the service layer), check the token's call limits and the person's role, read behind row-level security, and log every call.
