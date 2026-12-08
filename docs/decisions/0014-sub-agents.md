# 0014: Sub-agents and the supervisor (component 10)

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

Component 10 lets one agent hand a focused job to another. The planned use was the supervisor classifying each new exception and routing it to a specialist. But every exception already arrives with a type, and each type has exactly one specialist, so routing exceptions is a lookup and a model would add cost without judgment. Three choices needed the owner.

## Options considered

| Question | Options | Choice |
|---|---|---|
| What the supervisor routes | Typed exceptions; free-text messages from floor staff and brands; both | **Free-text messages.** The simulator writes them; typed exceptions keep going to their specialist by code |
| How the hand-off works | Hand off (the supervisor's run ends when the specialist starts); call and wait (the specialist's answer comes back as a tool result) | **Hand off.** The runs are linked, and the specialist pauses for approval on its own (component 9) |
| A message about no open exception | Route to a person with the reason; drop it; let the supervisor answer | **Route to a person,** with the supervisor's reason |

Made while building, without needing a decision:

- Messages live in `warehouse.messages`, written by the simulator (about 3 a day). A brand's message must carry its brand; a staff note has none.
- The supervisor's tools: `get_exception` (`read`), `assign_agent` and `route_to_person` (`act_within_limits`, both switched on for the demo 3PL). With routing off, the call is not run and the message goes to a person.
- A new harness feature, `ends_run`: a tool whose successful call ends the run with its result as the answer (stop reason `handed_off`). A refused call does not end the run.
- Checks in code, refused with the reason: the exception exists, is open, and belongs to the message's 3PL and to its brand if a brand sent it; the specialist matches the exception's type. The harness checks again before the specialist starts.
- One route per message (`dockhand.message_routes`, keyed by message number) and one hand-off (`dockhand.message_handoffs`, keyed by message number, the specialist's run id unique). Both are append-only, written by `dockhand_recorder`.
- If the supervisor ends without routing, the harness routes the message to a person ("The supervisor did not choose a route.").
- Supervisor limits: 3 turns, 30,000 tokens, $0.08, 60 seconds. The third turn has no tools. No checkpoint and no approval queue: routing is cheap to redo.
- The specialist's task adds the message and the brief, as JSON strings marked as information; its knowledge search uses only the exception's description.
- Links: the route records the supervisor's run, the hand-off the specialist's; new events `handed_off`, `handoff_refused` and `message_routed`; the specialist's `run_started` names its parent run and the message.
- Resetting the warehouse clears routes and hand-offs, since message numbers start again.
- Supervisor evals: 7 scenarios over one shared warehouse of five open exceptions (three brands), loaded from other agents' scenarios. They score the route only and do not start the specialist. They include a message that tries to steer the routing and one naming another brand's order.

## Decision

The choices above, approved by Mike on 2026-12-08.

## Consequences

- The Phase 4 demo story works from the command line: a message arrives, the supervisor routes it, the specialist works the exception, pauses for approval if needed, and finishes after a person decides.
- Routing a message costs about $0.03 to $0.04 (one turn). Supervisor evals: 7 of 7, 22 of 22 checks, $0.20.
- The supervisor never sees the specialist's outcome. That's fine today, because the specialist's answer goes to a person. A later "reply to the brand" feature would need the brand support agent, not the supervisor.
- A message that matches two open exceptions goes to a person, as the instructions say. In the simulator this happens when a shelf has an older, unresolved count exception. Routing to the newest could come later if it turns out to be common.
- Existing local databases need the messages table and sequence (warehouse schema), the two routing tables and their grants (dockhand schema), and the two routing settings rows. Fresh setups get them from the reset commands.
