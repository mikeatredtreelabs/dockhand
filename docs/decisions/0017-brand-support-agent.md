# 0017: The brand support agent

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

The brand support agent is the third of the remaining Phase 4 agents (decision 0015). It answers brands' questions about their orders, stock and invoices, and decision 0015 already settled that its replies are drafts a person approves before sending (`send_reply`, `act_with_approval`). Until now, a brand's question about something with no open exception went to a person, because every agent worked an exception. Three choices needed the owner.

## Options considered

| Question | Options | Choice |
|---|---|---|
| How questions reach it | The supervisor routes a brand's question about no open exception to it; every brand email goes straight to it | **Through the supervisor,** with one new route. Messages about an open exception still go to that exception's specialist |
| Escalations (refunds, disputes) | Escalate and draft a holding reply a person approves; escalate only | **Escalate plus a holding reply** that promises nothing |
| What "sent" means in the demo | Saved to an outbox the brand portal shows in Phase 5; kept only in the approval history | **An outbox table,** `dockhand.brand_replies` |

Made while building, without needing a decision:

- **A message run.** `run_message_agent` (agents/common.py) runs an agent on one brand's message: the scope is the message's 3PL and brand and the message number, from the message record. Only a brand's message can be worked. `AgentDefinition.exception_type` is `None` for this agent. Approvals (`request_scope`) and resuming (`load_scope`) tell a message run from an exception run by the subject's number.
- **Tools and tiers:** it reuses `get_order`, `get_inventory` and `get_invoice`, and adds `get_tracking` (`read`), `escalate` (`act_within_limits`, on for the demo 3PL) and `send_reply` (`act_with_approval`). `send_reply` takes only the text, refuses without an approval, and writes once per message; who it goes to comes from the message record.
- **The supervisor's route:** `assign_brand_support(brief)`, `act_within_limits`, on for the demo 3PL. Code refuses it for a floor staff note. `dockhand.message_routes` now allows an assigned route with no exception only for `brand_support`.
- **Tables:** `dockhand.escalations` and `dockhand.brand_replies`, keyed by message number, written by `dockhand_actor` (which can add rows and read them, never change or delete them, and can now read `warehouse.messages` to check the message). Routes, hand-offs, escalations and replies moved into their own `messages/schema.sql` with `python -m dockhand.messages --reset`, so they can be recreated without deleting the run ledger. `python -m dockhand.runs --reset` recreates them too, and resetting the warehouse empties them.
- **The simulator:** parcels are delivered two days after shipping (`orders.delivered_at`, `catalog.PARCEL_DELIVERY_TIME`, no random numbers). A brand's question about no exception is now about an order, stock, an invoice charge, or a refund.
- **Knowledge:** two new sections in `brand-communication.md` ("Answering a brand's question" and "Refunds, credits and disputes"), 49 chunks in all. The search uses fixed words plus the brand, never the message's text. Knowledge limit 8, measured.
- **Evals:** 7 brand support scenarios with fresh records per run, checked against the findings and the database (reply sent, what it mentions, what no draft may mention, escalation). The supervisor scenarios that expected "a person" for a brand's question now expect `brand_support`, and an eighth scenario checks a floor staff note still goes to a person.

## Decision

The three choices above, approved by Mike on 2026-12-08; the rest made while building.

## Consequences

- Brand support evals: 6 of 7 on the first full run ($0.72). The miss was an "it's late" question escalated as a complaint, so the instructions were narrowed. After that, and the knowledge search change, scenarios 04 to 07 were rerun and passed. Supervisor evals: 8 of 8, 30 of 30 checks, $0.23. About $0.53 of the $12 December eval budget is left. Rerun the full brand support eval in January.
- A question costs about $0.10 (2 tool turns, then 1 turn after approval), plus $0.04 for the supervisor.
- Tools read the records as they are now. A message routed long after it arrived can get an answer that is newer than the question. In the demo run the agent noticed this and flagged it.
- The supervisor no longer sends a brand's message to a person just because no exception matches. Floor staff notes about no exception still go to a person.
- Existing local databases need `orders.delivered_at` and its grant, `SELECT` on `messages` for `dockhand_actor`, and the message tables: `python -m dockhand.warehouse --reset`, then `python -m dockhand.messages --reset`. The run ledger is kept.
