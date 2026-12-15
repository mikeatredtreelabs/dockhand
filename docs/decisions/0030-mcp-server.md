# 0030: The MCP server

Status: approved by the owner, including the `mcp` package, and built (see "As built" at the end, and `docs/product/mcp-server.md`).

## Context

Phase 6 includes an MCP server: a way for AI assistants outside Dockhand, such as Claude Code, Claude Desktop or a 3PL's own app, to look things up in Dockhand.

MCP (the Model Context Protocol) is a standard for this. It has three roles:

| Role | What it is | Example |
|---|---|---|
| Host | The AI app a person types into. It runs the loop: send the question and tool list to the model, pass the tool the model picks to the right server, send back the result | Claude Code |
| Client | The part inside the host that connects to one server, asks it for its tools at start-up (`tools/list`), and forwards tool calls to it. One per connected server | Built into Claude Code; a 3PL writing its own host adds one from an MCP client library |
| Server | The program that offers tools, each with a name, a description the model reads, and input rules | What this record is about: Dockhand's |

A person connects their host to Dockhand's server once. After that they ask questions in plain words ("what's the status of ORD-000123?"); the model picks a tool from the descriptions, the host calls Dockhand's server, and the server runs the tool. The server never sees the person's words, only the tool name and its inputs.

Dockhand already has two ways to read its data. The agents' tools (`src/dockhand/tools/`) act for a 3PL as a whole: they run as `dockhand_agent`, which can read every 3PL's rows and relies on the run's scope in code. The REST API (`src/dockhand/api/`) acts for a signed-in person: it checks the person's role (`accounts/roles.py`) and reads as `dockhand_web` inside a transaction scoped to their 3PL and brand, so row-level security hides everyone else's rows. Its queries already live in store modules (`warehouse/store.py`, `runs/store.py`, `approvals/store.py` and others), shared code the endpoints call.

The product brief says the MCP server exposes Dockhand's tools "under the same permissions". An MCP caller is a person, so the permissions that fit are that person's.

## Options

**What the server's tools call:**

1. **The agents' tools.** Already written for a model and tested with one, and they cover things the API does not (photos, count history, brand rules, knowledge search). But they run as `dockhand_agent`, which sees every 3PL, and they don't know who the person is: a viewer and an admin would get the same access.
2. **The REST API over HTTP.** The MCP server is a separate program that calls `/api/...` like the website does. Common when another team or another deployment runs the MCP server (GitHub's works this way). Here it would mean a second program, a second hop, and passing the person's sign-in along.
3. **The same shared code the REST API uses, inside the same app.** The MCP tools call the store modules through `scoped_connection`, with the person's role checked by `allowed`, exactly as the endpoints do. The REST API and the MCP server become two thin front doors to one layer that holds the rules.

**How a caller proves who they are:**

1. **A fixed scope set when the server starts** ("Red Clay, everything"). Simplest, but no per-person permissions.
2. **Personal access tokens.** A person gets a long random token, shown once; their MCP host sends it with every call (`Authorization: Bearer ...`). Claude Code supports this directly (`claude mcp add --transport http ... --header`). GitHub and many other products offer the same.
3. **OAuth.** The standard for hosted connectors: the person clicks connect in Claude, signs in to Dockhand in a browser, and Claude receives a token. It is what a company's Claude Team or Enterprise account uses when IT adds a connector once for everyone. It needs Dockhand to act as an OAuth sign-in server, which is a larger piece of work.

**Where it runs:** a separate program started by the host on the person's computer (the "stdio" transport), or an address on Dockhand's API (the "Streamable HTTP" transport).

## Choice

- **The tools call the shared code the REST API uses (option 3).** Each tool checks the person's permission with `allowed(role, permission)`, refuses anyone still on a temporary password, and reads through `scoped_connection` as `dockhand_web`, so the same two walls apply as on the website: the query filters by 3PL and brand, and row-level security filters again. Logic that today sits inside an endpoint function and is needed by a tool (for example how an exception's state is worked out in `api/console.py`) moves into a shared function first, so the website and the MCP server use the same code. The agents' tools are not used.
- **Personal access tokens first, OAuth later.** Tokens work with Claude Code and with a 3PL's own app now. OAuth is the next step, needed before the server is offered to claude.ai or a company's Claude account; it is recorded here as the enterprise step, not built.
- **Streamable HTTP, at `/mcp` on the existing FastAPI app.** The same transport works on a laptop (`http://localhost:8000/mcp`) and when hosted, so only sign-in changes later. One app, one deployment.
- **Read only.** The first version offers lookups and changes nothing.
- **Built with the official MCP Python SDK** (the `mcp` package, 2.3.0 at the time of writing, pinned to an exact version). This is a new library and needs the owner's approval. The SDK's current documentation is checked when building, not remembered APIs.

### The first tools

A few tools with sharp descriptions, not one tool per endpoint: models choose worse among many similar tools, and a host may have other servers connected whose tools look alike. Each description says what the data is for (warehouse operations at a 3PL) and what its numbers look like.

| Tool | What it returns | Who may use it |
|---|---|---|
| `list_open_exceptions` | Open exceptions with type, brand, state and agent | `view_warehouse`: staff see their 3PL; a brand user sees their brand |
| `get_exception` | One exception (`EXC-000123`): what happened, the agent's proposed resolution, what is waiting | Staff (`view_console`) |
| `list_waiting_approvals` | Actions waiting for a person, with what the agent asked and why it was held | Staff (`view_console`) |
| `get_order` | One order (`ORD-000123`): status, lines, carrier, tracking, delivery; never the customer's name | `view_warehouse`, within the person's brand walls |
| `get_stock` | Stock on hand by product and shelf, optionally for one SKU | `view_warehouse` |
| `get_invoice` | One invoice (`INV-000123`): lines, credits, amount owed | `view_warehouse`, within the person's brand walls |

The order and invoice lookups exist today only for brand users (the portal's store functions filter by one brand); they gain a staff form that reads across the 3PL's brands, still behind row-level security.

### Personal access tokens

- **Made from the command line first:** `python -m dockhand.accounts token create --email ...` prints the token once; `token list` and `token revoke TOK-...` manage them. A page on the console can come later.
- **Stored only as a fingerprint**, like session tokens, in a new `accounts.access_tokens` table (TOK- numbers), read and written by `dockhand_auth`.
- **Expire after 30 days**, and stop working when revoked, when the user's login is turned off, or when their password changes (the token carries the user's `password_version`, as sessions do).
- **A token is the person:** same role, same 3PL, same brand. There are no separate token permissions in the first version.
- **Kept out of config files:** the docs show the token passed as an environment variable that Claude Code expands in `.mcp.json` (`"Authorization": "Bearer ${DOCKHAND_MCP_TOKEN}"`), never pasted into a file that is shared or committed.

### Security

- **Bearer token only.** `/mcp` ignores the session cookie, so a web page cannot use a signed-in browser to call it. For that reason the app's `X-Requested-With` check (which protects cookie-based requests) does not apply to `/mcp`; the token check takes its place.
- **Origin check.** The MCP specification requires servers to check the `Origin` header, so a web page cannot reach a server running on someone's own computer. Requests from a browser origin are refused.
- **Tool inputs are validated** against each tool's input rules before anything runs; numbers must match their format (`ORD-` and six digits, and so on).
- **Results are capped** in size and leave out free text the person could not see on the website.
- **Prompt injection is the host's risk too.** Some results include text a brand or a model wrote (a brand's question, a damage note). The host's model reads it. Dockhand cannot control another company's model, so the server returns such text as clearly labelled data and returns as little of it as the tool needs.
- **Every call is logged**: who, which tool, the inputs, the outcome and when, in an append-only table, written by `dockhand_auth` as it already records sign-in attempts. Never the token.
- **The live demo stays look-only.** The hosted demo has no password sign-in and offers no MCP server until OAuth is built.

## Consequences

- People reach Dockhand from their own AI assistant with exactly the access they have on the website: a brand user sees only their brand, a viewer can approve nothing, and another 3PL's rows stay invisible even if a tool has a bug.
- Moving shared logic out of the endpoints makes the API thinner and gives one place for each rule.
- Things the agents can read but the website cannot (photos, count history, brand rules, knowledge search) are not offered until there is a reason to add them to the shared layer, with permissions.
- Personal access tokens are a credential that lives on people's computers. Short expiry, revocation and the call log limit the damage of a leaked one. Not in the first version: a per-token rate limit, scoped tokens (for example read-only orders), and a console page to manage tokens.
- Claude.ai and company Claude accounts can't use the server until OAuth is built and the server is hosted.
- Actions through MCP, if ever added, would only add a request to the existing approvals tables, like the console's Approve button, and would never change the warehouse directly.

## Build plan

One pull request:

1. Add the `mcp` package (after approval) and check the SDK's current documentation for mounting a Streamable HTTP server in FastAPI and verifying bearer tokens.
2. Access tokens: the `accounts.access_tokens` table, the store functions, the `token` commands, tests.
3. Shared functions for what the tools need, moved out of the endpoint functions; the endpoints call them too and behave as before.
4. The MCP server at `/mcp`: token check, Origin check, the six tools with their permission checks, the call log; the middleware lets `/mcp` through its cookie-request check.
5. Tests: no token, an expired, revoked or old-password token, a disabled user and a temporary password are refused; a brand user cannot read another brand's order; a viewer cannot read approvals; inputs in the wrong format are refused; each call is logged without the token; the website's endpoints still pass their tests.
6. Docs: `docs/product/mcp-server.md` (what it does, how to connect Claude Code step by step, a sequence diagram from question to answer), `docs/security.md`, `docs/architecture.md`, `AGENTS.md`.
7. A live check: connect Claude Code on the owner's computer to `http://localhost:8000/mcp`, ask for an order's status, and confirm the call in the log.

## As built

- The server is `src/dockhand/mcp/` (`server.py`, the tools; `endpoint.py`, the `/mcp` address) and the shared service layer is `src/dockhand/services/` (`exceptions.py`, `orders.py`, `invoices.py`); the console and portal endpoints now call it, with the same answers as before. Tokens and the call log are `src/dockhand/accounts/tokens.py`, in `accounts.access_tokens` and `accounts.mcp_calls`.
- The token check is our own, in `endpoint.py`, not the MCP library's sign-in support: the library's expects an OAuth sign-in server and would advertise one, which Dockhand does not have yet. When OAuth is built, it moves to the library's.
- `Origin`: any request carrying one is refused, since an MCP host does not send it and a browser always does. `Host` must be in `MCP_ALLOWED_HOSTS` (local names by default). Both are checked per request in `endpoint.py`; the library's own copy of these checks is off.
- The library runs stateless with plain JSON answers: each request stands alone, which also suits a host that runs many copies of the API.
- Tokens start with `dh_pat_`, so secret scanners and people can recognize one; they last 30 days by default, at most 90.
- The call log is written as `dockhand_auth`, which can add to it but not read, change or delete it. If a call cannot be logged, it fails.
- Tokens and the call log are left out of the hosted database snapshot (`python -m dockhand.hosting load`).
- Tests: `tests/test_mcp_server.py` (22), speaking MCP's JSON-RPC over HTTP as Claude Code would.
- Live check (2026-12-15): Claude Code (`claude -p` on Haiku, with only this server connected) was asked in plain words how many exceptions were open, the newest three, and the stock of KRC-HOUSE-12. It chose `list_open_exceptions` and `get_stock` on its own and answered from the local demo database; both calls are in the log. It noted the list did not say how many there were in all, so list tools now return `total` beside `shown`. The token was revoked afterwards.
