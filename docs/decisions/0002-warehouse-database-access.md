# 0002: Warehouse simulator storage and database access

- **Status:** Accepted
- **Date:** 2026-12-06

## Context

The simulated warehouse system needs somewhere to keep its brands, products, ASNs, receipts, orders and exceptions. Dockhand's agents will read this data through tools from Phase 1, and Phase 5 adds tenant and brand isolation with PostgreSQL row-level security. PostgreSQL already runs locally through Docker Compose (decision 0001). AGENTS.md requires approval for any library beyond the ones in decision 0001.

## Options considered

| Option | For | Against |
|---|---|---|
| In-memory Python objects | No new library; fastest to build | Data is lost when the program stops; the agents' tools and tenancy would need rework when moving to the database |
| PostgreSQL with `psycopg` and plain SQL | Every query is visible and easy to explain; one small library; the data model is the real one from day one | More SQL to write by hand than with an ORM |
| PostgreSQL with SQLAlchemy (an ORM, which maps tables to Python classes) | Less hand-written SQL; built-in migrations through Alembic | Hides the SQL that runs; a larger library to learn and explain |

## Decision

PostgreSQL from the start, accessed with `psycopg` (version 3) and plain SQL. On 2026-12-06 Mike chose the database option, for which `psycopg` was the recommended library.

The warehouse tables live in their own PostgreSQL schema, `warehouse`, separate from Dockhand's own tables (added later), because the warehouse data belongs to the 3PL's system, not to Dockhand.

## Consequences

- The table definitions are one readable file, `src/dockhand/warehouse/schema.sql`. Resetting the simulator drops and recreates the `warehouse` schema.
- There are no migrations yet. When Dockhand's own tables need to change without losing data (Phase 3 or 4), a migration approach has to be chosen. That will be a new decision.
- Database tests run against a separate `dockhand_test` database locally and a throwaway PostgreSQL service in CI.
- The local Docker database listens on port 5433, not the default 5432, so it does not clash with a PostgreSQL installed directly on the developer's machine.
