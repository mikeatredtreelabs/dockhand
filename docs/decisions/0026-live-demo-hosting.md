# 0026: Live demo and hosting

- **Status:** Accepted
- **Date:** 2026-12-09

## Context

Phase 5 step 7 deploys the public live demo and decides two things left open since decision 0019: the hosting platform, and how the public demo reaches the model. The owner uses only the Claude subscription, which can't serve the public (decision 0003), and doesn't want an API key.

## Options considered

| Question | Options | Choice |
|---|---|---|
| Hosting | (owner's choice) | **Vercel** |
| What visitors can do | Look only, at recorded runs; replay recorded answers to their clicks; live agents on an API key with a hard cap | **Look, don't act** |
| Database | Neon; Supabase (both through the Vercel Marketplace) | **Neon** |
| Getting in | One-click roles; a published shared password; only after a demo request | **One-click roles** |

Made while building, without needing a decision:

- **Two Vercel projects** from one repository (the Next.js app from `web/`, the FastAPI backend from the root), not the beta Services feature. The website passes `/api` through to the backend.
- **Demo mode is a server setting** (`DEMO_MODE`). The API refuses every change except entering the demo, signing out and demo requests; password sign-in is off. On the hosted database the writing desks are read-only as well.
- **At most 300 demo sessions an hour,** from everyone together.
- **The hosted data is a snapshot** of the local demo database, loaded with `python -m dockhand.hosting load`, without sessions, sign-in attempts, demo requests or run conversations, and with every password replaced by an unknown one. Database users get new random passwords (`roles`).
- **The whole backend is deployed** with its dependencies; it fits the 500 MB limit for Python functions.

## Consequences

- The demo costs nothing per visitor and needs no API key; no agent, worker or simulator runs in it.
- The demo is frozen: refreshing it means reloading a new snapshot.
- Visitors can't try approving or asking questions; the website says why and offers a demo request.
- Demo requests from the hosted site land in the hosted database; the owner reads them with `python -m dockhand.sales`, with `DATABASE_URL` set to the hosted owner connection.
- Both projects deploy on every merge to `main` through Vercel's GitHub connection; other branches are skipped (`ignoreCommand` in `vercel.json`), since previews would have no database settings.
