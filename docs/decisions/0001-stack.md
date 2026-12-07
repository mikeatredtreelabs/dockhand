# 0001: Technology stack

- **Status:** Accepted
- **Date:** 2026-12-04

## Context

Dockhand needs an agent harness, a backend API, a frontend (marketing site, operations console, brand portal), a model provider and a database. The harness must be built without an agent framework so that every part can be explained. A later rebuild in LangGraph (Project 2) should be directly comparable.

## Decisions

| Area | Choice | Options considered | Why |
|---|---|---|---|
| Harness | Python | C#, TypeScript | The most widely used language for AI engineering; LangChain and LangGraph are Python-first, so Project 2 compares like with like |
| Backend | FastAPI (Python), managed with `uv` | ASP.NET Core, Node | Same language as the harness, so agents and API share code with no cross-language calls |
| Frontend | Next.js + React, TypeScript | React + Vite, decide later | One app can serve the website, console and portal; the most common React setup. Built in Phase 5 |
| Model provider | Anthropic Claude first | OpenAI first, two providers from the start | Strong at tool use and agent work, with fast and strong tiers for routing. The model client stays provider-neutral, and a second provider is added later to prove it |
| Database | PostgreSQL with pgvector | SQLite first, SQL Server | Row-level security for 3PL and brand isolation, pgvector for retrieval, and JSON columns for saved runs, all in one database |
| Tooling | uv, Ruff, pytest, GitHub Actions | pip/Poetry, flake8/black | One fast tool each for environments, linting and formatting, and tests |

## Consequences

- Two languages in the repository: Python (`src/`) and TypeScript (`web/`, from Phase 5).
- PostgreSQL runs locally in Docker; hosting is still open.
- The model client must not leak Anthropic-specific types into the rest of the harness, so a second provider can be added without changing the loop.
