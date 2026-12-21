# The checkers: reply checker and message screen

Two small agents check other text before anything acts on it (decision 0039). They run on the same harness as the eight agents, with their own prompt files and routes, but **no tools**: they read and advise, and can't look anything up or change anything.

| Checker | Reads | Verdict | What happens |
|---|---|---|---|
| Reply checker (`reply_check`) | A brand's message, brand support's drafted reply, everything the agent looked up | `ok` or `check`, with problems | Shown on the approval page; the person still decides |
| Message screen (`message_screen`) | A brand's message, before the supervisor | `route` or `person`, with a category and reason | `person` sends the message to a person and no agent runs |

## How it works, step by step

1. A brand's message arrives (portal question or email). Personal data is masked when it is loaded (decision 0038).
2. The **message screen** reads it. Abuse, off-topic text (spam, a request for a poem) and manipulation ("ignore your instructions", a fake system notice) go to a person, with the reason recorded on the route. Everything else, including blunt or frustrated questions and refund requests, goes on. No usable verdict also means a person.
3. The supervisor routes the message, and brand support drafts a reply that pauses for a person.
4. The **reply checker** reads the draft beside the brand's message and every lookup the agent made. It flags facts the lookups don't support, promised refunds, credits or dates, another brand's information, instructions followed from the message, a rude tone, and copied placeholders such as `[phone number removed]`.
5. When a person opens the approval, the page shows "Checks on this reply": the **numbers check** (plain code: every record number, date, code, amount and number of 10 or more in the draft must appear in the lookups), the checker's verdict and problems, and a link to the checker's run. Amounts match a lookup's number as written, or a field given in cents (`total_cents`) converted to dollars. The audit trail keeps only the first 4,000 characters of each lookup, so when one was cut the page says a flagged number may be one the agent did see.

```mermaid
sequenceDiagram
    participant B as Brand
    participant S as Message screen
    participant SV as Supervisor
    participant BS as Brand support
    participant RC as Reply checker
    participant P as Person (approval page)
    B->>S: message (personal data masked)
    alt abuse, off topic or manipulation
        S->>P: sent to a person, with the reason
    else ordinary question
        S->>SV: route it
        SV->>BS: hand off
        BS->>BS: look up records, draft reply (paused)
        BS->>RC: draft, message, lookups
        RC-->>P: verdict and problems
        Note over P: plus the numbers check, in code
        P->>B: approve, and the reply is sent
    end
```

## Design decisions and tradeoffs

- **An agent, not a side call.** Running the checkers as agents means their cost is in the ledger and the monthly budget, every call is in the event stream, the model comes from the routing policy, and evals and the eval gate measure them, with no new machinery.
- **No tools.** A checker can only advise or hand a message to a person, so a prompt injection aimed at it can't do anything else.
- **Advise, don't block replies.** Every reply already waits for a person; the checker makes that person's look sharper. The screen's only power is to send a message to a person, which is safe.
- **Lenient screen.** It is told to route anything that could be a real question, because everything downstream (scope from records, the permission hook, a person on every reply) still holds for messages it passes.
- **Cheap models.** Both are on the `fast` tier (Haiku): about $0.002 a check.

## Files

`src/dockhand/agents/reply_check.py`, `src/dockhand/agents/message_screen.py`, their prompts in `src/dockhand/agents/prompts/`, the numbers check in `src/dockhand/reply_numbers.py`, the runner `run_review_agent` in `src/dockhand/agents/common.py`, the wiring in `src/dockhand/messages/route.py`, evals in `src/dockhand/evals/reply_check.py` and `src/dockhand/evals/message_screen.py`.

## In short

A second, cheaper model checks the first one's work: it reads every drafted brand reply beside the records the agent looked up and tells the person approving what to look at, while plain code checks every number. Before any agent starts, the same kind of checker screens brands' messages and sends abuse, spam and attempts to steer the AI straight to a person. Both run on the same harness as every agent, so they are budgeted, traced and measured by evals like everything else, and neither can do anything but advise.
