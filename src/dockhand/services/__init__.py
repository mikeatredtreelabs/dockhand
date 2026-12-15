"""The service layer: what the website's API and the MCP server both answer from.

Dockhand has two front doors for people: the REST API (src/dockhand/api/), which the
website calls, and the MCP server (src/dockhand/mcp/), which AI assistants such as Claude
Code call (decision 0030). Both should give a person exactly the same view of the same
data, so the work of turning database rows into an answer lives here, once:

    REST API endpoint ─┐
                       ├─> service function ─> store module (SQL) ─> PostgreSQL
    MCP tool ──────────┘

Each function takes a connection the caller has already scoped to the signed-in person's
3PL and brand (api/db.py: scoped_connection, as dockhand_web, behind row-level security) and
that person. Checking the person's role is the front door's job, before it calls in here.
"""
