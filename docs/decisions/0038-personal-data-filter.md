# 0038: A personal-data filter on free text

## Context

Brands and floor staff write free text: emails, portal questions, notes. Free text can hold personal data no agent needs to answer a 3PL's question: a card number, a Social Security number, a bank account, a customer's email address or phone number. Until now that text went to the model as written, and was saved with the run in its checkpoints (component 9) and event stream (component 8), so it ended up with the model provider, in the logs and in the audit trail. A brand reply drafted by an agent was checked only by the person approving it.

This is the first of two guardrail changes the owner chose. The second is a checker model on drafted replies and an input screen on incoming messages.

## Options

1. **Detect with plain rules in our own code** (patterns plus the checksums cards and IBANs use). Same answer every time, no new library, nothing sent anywhere. Misses data a pattern can't describe, like a name or an address. (Chosen.)
2. **A library such as Microsoft Presidio**, which adds named-entity models for names and addresses. Better recall, but a large new dependency that needs the owner's approval, and it would still need the rules above for card numbers.
3. **A cloud service** (for example Amazon Comprehend's PII detection). Good recall, but it sends the text to another company to find out whether it is sensitive.
4. **What to do on a match:** refuse, mask (replace with a placeholder), or only flag for a person. (The owner chose refuse and mask: see below.)

## Choice

Option 1, in `src/dockhand/privacy.py`. It finds card numbers (13 to 19 digits passing the Luhn checksum), Social Security numbers, bank account numbers (digits after words such as "bank account" or "routing", and IBANs passing their mod-97 check), email addresses and phone numbers written with separators. Card, Social Security and bank account numbers are `SENSITIVE`: a 3PL never needs them.

- **Portal questions** holding sensitive numbers are refused (422) with a plain message, before anything is stored (`api/portal.py`). Email addresses and phone numbers are allowed.
- **Every message an agent reads is masked** when Dockhand loads it (`messages/store.py`): `555-201-7788` becomes `[phone number removed]`. So none of it reaches the model, the checkpoints or the events, for the supervisor and for the specialist it hands to. The warehouse's own copy stays as it arrived: it is the 3PL's record, in the 3PL's system.
- **Drafted replies:** the approval page warns the person about personal data in the draft, or about a placeholder the agent copied (`api/console.py`, `warnings`). `send_reply` refuses a reply holding sensitive numbers even after approval (`tools/brand_support.py`), so a missed warning still can't send one. A phone number or email address in a reply is allowed, since the 3PL may give its own, and the person is warned.
- **Evals:** the brand support eval can check `model_never_saw`: text that must not appear in any of the run's checkpoints or events. Scenario `08-customer-contact-details` plants a customer's email address and phone number in a brand's message.

## Consequences

- Payment and identity numbers never reach the model, the run's records or a brand; contact details never reach the model or the run's records.
- No model call, so no cost, and a test for every pattern. Checked against every tracking number the simulator makes, every SKU and every knowledge document: no false alarms.
- Patterns miss what they can't describe (a name, an address, a number spelled out). Every brand reply still waits for a person, and the checker model (next) adds a second look.
- The warehouse's copy of a simulator email or a floor note still holds what was written. A real connector to a 3PL's warehouse system would leave the same: masking happens where Dockhand reads, not in the 3PL's system.
- The message loader is shared, so the eval gate runs every agent on this change. Scenario 08 passed 14 of 14 checks on its own ($0.006), so brand support's baseline is now 8.
