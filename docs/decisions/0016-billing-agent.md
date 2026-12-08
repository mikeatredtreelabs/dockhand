# 0016: The billing agent

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

The billing agent is the second of the remaining Phase 4 agents (decision 0015). It explains charges, checks them against the brand's contract, and handles disputes, with any credit or refund approved by a person (product brief). Nothing in the demo billed anyone yet, so the simulator needed invoices, contracts and disputes, and four choices needed the owner.

## Options considered

| Question | Options | Choice |
|---|---|---|
| How often invoices are made | Weekly; monthly, as most 3PLs bill | **Weekly,** so the demo has disputes within days of simulated time |
| Where disputes come from | Typed exceptions and brand emails; emails only | **Both:** the simulator raises `billing_dispute` exceptions, and some reach the supervisor as brand emails |
| Credits | Always a person; small ones on their own under a limit | **Always a person,** whatever the amount |
| Eval budget | Raise December to $12; wait for January | **Raised to $12 for December 2026;** back to $5 in January |

Made while building, without needing a decision:

- **Data:** `rate_cards` (prices in cents and two contract terms: whether damaged units are charged for receiving, and free pallets per week), `storage_snapshots` (pallets when a week closes, 40 cases to a pallet), `invoices` and `invoice_lines` (four lines; the orders line lists the orders billed), and `credits`. Kettle Ridge isn't charged receiving on damaged units; Switchgrass gets 2 free pallets; Barkwell has no special terms.
- **Pricing in one place:** `warehouse/billing.py`'s `price` is plain arithmetic, used by the simulator to make invoices, by `draft_credit` to re-price a line, and by the evals. A credit is always billed minus that.
- **Mistakes:** about 30% of invoices get one (a rate about 20% high, an order billed twice, or a contract term ignored). The brand disputes 80% of wrong lines and 15% of right invoices. Own random generator (seed + 7).
- **Tools and tiers:** `get_invoice`, `get_rate_card`, `get_activity_log` are `read`; `draft_credit` is `act_with_approval` and takes only a line and a reason. It refuses without an approval, for a line not overbilled, or twice per line.
- **Database users:** `dockhand_actor` reads only what re-pricing needs (orders column by column, never the customer's name) and can only `INSERT` credits. The `credits` table checks that the amount equals billed minus correct.
- **Knowledge:** a `billing-disputes.md` procedure and a "Billing" section in each brand's document. Knowledge limit 12, measured.
- **The complaint** reaches the model as a JSON string marked as the brand's words.
- **Evals can reject:** a scenario can say `decision = "rejected"`; the runner rejects the held call instead of approving it.
- **The supervisor** knows the billing specialist and lists a dispute by invoice and line.

## Decision

The four choices above, approved by Mike on 2026-12-08; the rest made while building.

## Consequences

- Billing evals: 7 of 7, 62 of 62 checks, $1.15. Supervisor evals unchanged: 7 of 7, $0.20. About $1.90 of the $12 December eval budget is left.
- Credit runs use all 4 tool turns plus a short resumed part, about $0.17 in all.
- Storage grows in the simulator, because it receives more than it ships; after six weeks a brand stores about 60 pallets. Harmless for billing, but worth knowing.
- Existing local databases need the new sequences, tables, rate card rows, the exceptions column and type check, and the grants. Fresh setups get them from the reset commands.
