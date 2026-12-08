# 0015: The remaining Phase 4 agents, and the damage and claims agent

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

With components 9 and 10 built, Phase 4 still needs four agents from the plan: damage and claims, billing, brand support and operations briefing. They differ only in instructions, tools and permissions, but each needs new simulator data, and two of them raise product questions: what a "photo" is in a text-only demo, and whether a reply to a brand can go out without a person. The eval budget was also nearly spent for December.

## Options considered

| Question | Options | Choice |
|---|---|---|
| Build order | Damage first; billing first; all four in one change | **Damage and claims, then billing, brand support, operations briefing,** one pull request each. Damage is the first agent with a tool that always needs a person, so it tests the most new ground |
| Damage "photos" | Real images read by the model; written descriptions | **Written descriptions,** made by the simulator. Same judgment, no image storage, no extra cost |
| Brand support replies | Sent at once; drafts a person approves before sending | **Drafts a person approves** (`send_reply`, `act_with_approval`). In Phase 5 each 3PL can let routine answers send on their own |
| December eval budget | Wait for January; raise it | **Raised to $10 for December 2026** on `dockhand_eval`; set back to $5 in January |

Made while building the damage agent, without needing a decision:

- **Simulator:** every ASN gets one of two freight carriers and every shipped order one of two parcel carriers with a tracking number. About 5% of unloaded trucks bring damaged units (`receipt_lines.damaged_qty`); a 1.5% chance each hour (about 1% of deliveries) that a customer reports one unit of a recent order damaged. Each damage gets a report (`damage_reports`), two photo descriptions (`damage_photos`, 60% pointing at the carrier) and a `damage` exception. Own random generators (seed + 5, + 6), so earlier history per seed is unchanged.
- **Tools and tiers** (`policies/default.toml`): `get_shipment` and `get_photos` are `read`; `record_damage` is `act_within_limits` against `auto_adjust_limit` ($200 for the demo 3PL); `open_carrier_claim` is `act_with_approval`, the first tool in that tier. Both acting tools take everything from the exception's report; the model only writes the claim's notes.
- **Procedure** (`damaged-goods.md`, renamed from `receiving-damage.md`): carrier damage at the dock only if noted on the delivery receipt; a parcel crushed or torn in transit is the carrier's; unclear means warehouse. Claims only for carrier damage worth $50 or more, within 9 days. Dock damage is always recorded; damage after delivery is not.
- **Brand rules:** Kettle Ridge disposes once the brand confirms by email; Switchgrass never disposes (hold for the brand); Barkwell destroys once the brand confirms in writing.
- **Damaged stock** goes in a `damaged_goods` table, not an inventory row, so no stock lookup sees it.
- **`dockhand_actor`** gains `SELECT` on the three damage tables it uses, `INSERT` on `damaged_goods` and `carrier_claims`, and the claim sequence; no `UPDATE` or `DELETE`.
- **A run can pause twice** (a held record over $200, then the claim). No harness change was needed: a resumed part can already pause. The eval runner now approves pauses in a loop.
- **Knowledge limit 12** for this agent. With 6, the procedure's cause and claim sections were crowded out for some brands by the brand's other rules; measured, 12 finds them all.
- **The supervisor** knows the damage specialist, and its summary of a damage exception names the SKU, units and shipment.
- **Evals:** 7 scenarios, including two pauses, a too-small claim, damage after delivery, a packing error and a photo description that tries to raise the claim and skip approval.

## Decision

The four choices above, approved by Mike on 2026-12-08; the rest made while building.

## Consequences

- Damage evals: 7 of 7, 64 of 64 checks, $1.03 (with the knowledge limit at 12; $0.96 at 6). Supervisor evals unchanged at 7 of 7, 22 of 22, $0.20.
- After these runs about $1.25 of the $10 December eval budget is left: not enough for the billing agent's evals this month without raising it again, which is the owner's call. In January: `UPDATE dockhand.ai_budgets SET monthly_usd = 5.00` on `dockhand_eval`.
- A claim run uses all 4 tool turns, so there is no slack if the model needs `get_brand_rules`. The knowledge search returning the brand's rule is what makes it fit.
- Existing local databases need the new columns, tables, sequences, grants, the replaced exception type check, and the `record_damage` settings row for the demo 3PL. Fresh setups get them from the reset commands.
