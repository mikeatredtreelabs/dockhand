# Guardrails

A guardrail is a check on what goes into a model or comes out of it, so a bad input or a bad output is caught by code instead of relied on the model to avoid. Dockhand's main safety comes from the harness (scope from the run, permission tiers, people approving actions; see `security.md`). Guardrails are the checks on the text itself.

## What it does

| Guardrail | Checks | Where | Status |
|---|---|---|---|
| Input shape | Every tool input against its schema; question length; questions per day | `harness/tools.py`, `api/portal.py` | Built |
| Personal data | Card, Social Security and bank account numbers, email addresses, phone numbers in free text | `privacy.py` (decision 0038) | Built |
| Reply format | Every model reply is one JSON action, checked in code | `harness/model_client.py` | Built |
| Answer checks | Receiving and inventory findings against the records | `harness/checks.py` (decision 0036) | Built |
| A person approves every brand reply | Nothing reaches a brand unseen | `policies/default.toml` (decision 0017) | Built |
| Checker model | A second, cheaper model reviews drafted replies and screens incoming messages | | Planned (next) |

## How the personal-data filter works, step by step

1. A brand asks a question in the portal. If it holds a card, Social Security or bank account number, the API refuses it with a plain message and stores nothing. Email addresses and phone numbers are allowed.
2. Messages (portal questions, emails, floor notes) are stored as written in the warehouse's `messages` table: that is the 3PL's record.
3. Whenever Dockhand loads a message for an agent (`messages/store.py`), `privacy.mask` replaces each piece of personal data with a placeholder, such as `[phone number removed]`. The supervisor, the specialist it hands to, the checkpoints and the event stream only ever see the masked text.
4. When brand support drafts a reply, the run pauses for a person. The approval page lists warnings: personal data in the draft, or a placeholder the agent copied into it.
5. If the person approves, `send_reply` checks once more and refuses a reply holding a card, Social Security or bank account number.

```mermaid
flowchart LR
    Brand["Brand: portal question or email"] --> Portal{"Card, SSN or bank number?<br/>(portal only)"}
    Portal -- yes --> Refused["Refused, nothing stored"]
    Portal -- no --> Stored[("warehouse.messages<br/>as written")]
    Stored --> Mask["messages/store.py<br/>privacy.mask"]
    Mask --> Agents["Supervisor and specialist<br/>see only masked text"]
    Agents --> Saved[("Checkpoints and events<br/>masked")]
    Agents --> Draft["Drafted reply"]
    Draft --> Page["Approval page<br/>warnings"]
    Page -- approved --> Send{"send_reply:<br/>sensitive numbers?"}
    Send -- yes --> NotSent["Refused"]
    Send -- no --> Outbox["Brand's outbox"]
```

## How it finds things

Plain patterns, no model, so the same text always gives the same answer:

- **Card numbers:** 13 to 19 digits (spaces, dashes, dots or slashes allowed) that pass the Luhn checksum all card numbers pass. Most other long numbers fail it.
- **Social Security numbers:** `123-45-6789` with dashes (never starting 000, 666 or 9), or 9 digits after "SSN" or "social security".
- **Bank account numbers:** 6 to 17 digits after "bank account", "checking account", "savings account", "routing" or "ABA", and IBANs that pass their mod-97 check. A bare "account 884213" is left alone: it is usually a customer number.
- **Email addresses** and **phone numbers** written with separators (`555-201-7788`, `(555) 201-7788`, `+1 555 201 7788`).

Every tracking number the simulator makes, every SKU and every knowledge document was checked: none is flagged.

## Design decisions and tradeoffs

- **Rules, not a model or a service** (decision 0038). The same answer every time, a test for each pattern, no cost, and the text never leaves Dockhand to be checked. The price is recall: names, addresses and spelled-out numbers are missed.
- **Mask where Dockhand reads, not where the 3PL stores.** The warehouse's records belong to the 3PL. Masking in one loader covers every agent and everything a run saves.
- **Refuse what is never needed, mask what might be mentioned.** No 3PL question needs a card number, so the portal refuses one and a reply can never carry one. A customer's phone number might be mentioned in passing, so it is masked rather than refused.
- **Two checks on replies.** A warning for the person, and a refusal in the tool after approval, so one missed warning can't send a card number.

## In short

Free text from brands can carry personal data the agents never need. Dockhand refuses payment and identity numbers at the portal, masks personal data before any agent reads a message (so it never reaches the model, the run's records or the audit trail), warns the person approving a reply, and refuses to send a reply holding payment or identity numbers. It uses plain, tested rules, so it is predictable and free, and every reply still has a person reading it.
