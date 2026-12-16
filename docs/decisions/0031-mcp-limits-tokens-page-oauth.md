# 0031: MCP call limits, a tokens page, and OAuth

Status: approved by the owner. Built in three pull requests, in this order: call limits, the tokens page, OAuth. Each part below says whether it is built.

## Context

Decision 0030 built the MCP server with personal access tokens and listed what was missing:

- **Call limits.** A token could make unlimited calls, so a script looping on a leaked or misused token could hammer the database.
- **A console page for tokens.** Tokens could only be made and revoked from the command line, by the owner.
- **OAuth.** A person had to copy a token into their assistant's settings. Claude on the web (claude.ai) and a company's Claude account can only connect to a server that signs people in with OAuth.

## Options and choices

### Call limits

- **Options:**
  - Count calls in memory. This is lost on restart, and wrong when the host runs several copies of the API.
  - A cache service such as Redis. This is a new service and a new library.
  - Count from the existing call log.
- **Choice:** count from the call log (`accounts.mcp_calls`). Before each tool call, the server counts the token's calls in the last minute and the last day.
- **Limits:** 30 a minute and 500 a day per token. This is the owner's choice, kept low like the demo's other limits.
- **Over a limit:**
  - The call is refused with "try again in about N seconds" and logged as `limited`.
  - Refused calls count toward the limit; calls refused for the limit itself do not.
  - The login desk (`dockhand_auth`) may read only the token number, outcome and time of each call, never the person, the tool or the inputs.

### The tokens page

- **Options:** each person manages only their own tokens; or that, plus admins see and revoke every token of their 3PL's users.
- **Choice:** own tokens, plus admins see all (the owner's choice). An admin can then stop the token of someone who left or lost a laptop, and sees the MCP call log.

### OAuth

- **Options:**
  - **Dockhand itself** acts as the OAuth authorization server (the part that signs people in and hands out tokens), reusing Dockhand's own sign-in.
  - **An outside identity provider,** such as Microsoft Entra ID or Auth0, signs people in, and Dockhand only checks its tokens.
- **Choice:** Dockhand itself (the owner's choice), matching how sign-in was built (decision 0019). The MCP library supplies the standard endpoints; Dockhand stores clients, codes and tokens, and the website shows the sign-in and Allow page.
- **Where:** locally and on the hosted demo (the owner's choice), so Claude on the web can connect too. The hosted demo is look-only: there the Allow page offers the demo roles, as the `/demo` page does, and the tools stay read-only.

## Consequences

- One person's assistant cannot overload Dockhand, and every refusal is in the log.
- Tokens are managed in the console, not only by the owner on the command line.
- With OAuth, people connect by pasting an address and signing in; no token is copied by hand. Personal access tokens stay, for scripts.
- The hosted demo will offer an MCP server, so anyone can connect an assistant to the invented demo data, read only and within the call limits.

## As built

- **Call limits: built.**
  - Code: `CALL_LIMITS` and `wait_before_next_call` in `src/dockhand/accounts/tokens.py`, checked first in `_answer` in `src/dockhand/mcp/server.py`.
  - Schema: the call log has an index by token and time, and the `limited` outcome.
  - Two calls arriving at the same moment can both pass when one call is left, so a limit can be passed by a call or two. It is a brake, not an exact meter.
  - Tests are in `tests/test_mcp_server.py`.
- **Tokens page: built.**
  - Pages: `/tokens` in the console and `/portal/tokens` in the brand portal (`web/components/TokensPanel.tsx`); API in `src/dockhand/api/tokens.py`; rules in `src/dockhand/accounts/tokens.py`.
  - Everyone may manage their own tokens (`manage_own_tokens`, every role). Making one asks for the password again, counted toward the sign-in lockout; at most 10 working per person (`MAX_ACTIVE_TOKENS`). These run as the login desk, always for the signed-in person.
  - Admins see and revoke every token of their 3PL and read its latest 100 calls, as the admin desk, which row-level security holds to the 3PL and column grants keep from the fingerprints. An admin's revoke is logged in `accounts.admin_changes`.
  - Schema: `access_tokens.revoked_by`; a check that no token lasts more than 90 days; a trigger that refuses any change to a revoked token; row-level security on `access_tokens` and `mcp_calls`.
  - The page shows the token once, with the `claude mcp add` command filled in (`MCP_URL`).
  - Off in the live demo, like the MCP server: the link is hidden and the token API answers 404. The hosted database has no token tables yet; OAuth on the demo will need it reloaded.
  - Tests in `tests/test_tokens_page.py`. Checked live on 2026-12-16: a token made through the website answered a tool call, the admin saw it and the call, revoked it, and the next call was refused.
- **OAuth: built.**
  - The MCP library supplies `/register`, `/authorize`, `/token`, `/revoke` and the two description files (`src/dockhand/mcp/oauth.py`); Dockhand's storage is in `src/dockhand/accounts/oauth.py`, the Allow page is `web/app/connect/page.tsx` with its API in `src/dockhand/api/oauth.py`.
  - Dynamic client registration; every app is a public client (a secret would prove nothing when anyone can register). Return addresses must be https or localhost. Caps from everyone together: 60 registrations and 300 requests an hour.
  - PKCE; codes work once for 5 minutes; access keys last 1 hour, refresh keys 30 days and work once; a reused code or refresh key revokes the connection. Keys are tied to `MCP_URL` (resource indicator) and to the person's password version.
  - Connections (`CON-` numbers) are on the Tokens page, with Disconnect; admins see and disconnect their 3PL's, logged in the change log. The call limits count per connection.
  - The MCP tables are now in `src/dockhand/accounts/mcp_schema.sql`, so `python -m dockhand.hosting mcp-tables` can add them alone to the hosted database (the owner's choice: no full reload).
  - In the live demo: `/mcp` is on, with OAuth keys only; the Allow page offers the three demo roles; the Tokens pages stay off.
  - Settings: `MCP_URL`, `WEB_URL`, `MCP_ALLOWED_HOSTS`.
  - Tests in `tests/test_mcp_oauth.py` (28). Checked live on 2026-12-16 against the local API and website: discovery from the 401, registration, the Allow page, sign-in and Allow, the code swapped, a tool call as the viewer, a refresh, the connection on the Tokens page, Disconnect, then 401.
  - Library quirk: its `/revoke` form wants a `client_secret` field even from an app without one.
