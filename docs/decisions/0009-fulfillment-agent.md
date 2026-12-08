# 0009: The fulfillment agent, short picks in the simulator, and customer names

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

Phase 2's third and last agent handles fulfillment exceptions. AGENTS.md lists short picks, orders at risk of missing their ship-by date, and address problems. The simulator never produced a fulfillment problem: it shipped every order that had enough stock on record. The agent also needs to read orders, which hold customers' names.

## Options considered

**Scope.** All three kinds of fulfillment exception, or short picks only. Every short pick carries its ship-by deadline, so "at risk" matters inside it; address problems need new data nothing else uses.

**Write tools.** `reallocate_order` and `hold_order` now, or proposals only until Phase 3's permission tiers.

**Where alternate stock comes from.** Without a second shelf for any product, "check other locations" (step 1 of the procedure) could never succeed. Options: add reserve shelves to the catalog, or only in eval fixtures.

**Customer names.** Grant the agent user all of `orders`, build a view without the name, or grant column by column.

## Decision

Approved by Mike on 2026-12-08:

1. **Short picks only, proposals only.** Read-only tools: `get_order`, `find_alternate_stock` and the shared `get_brand_rules`.
2. **The simulator makes short picks.** About 3% of orders the picker tries come up short (about one a simulated day); the order becomes `held` and a `short_pick` exception is raised. Six of the twelve products start with stock on a reserve rack. Short picks use their own random generator (seed + 2), so receiving history is unchanged. Receiving and shipping now use each product's home shelf only.
3. **Rules.** The procedure gains the incoming-truck rule: wait for a truck that brings at least the missing units at least four hours before ship-by. Brand rules for orders that cannot be filled: Kettle Ridge asks to split, Switchgrass never splits and asks for nothing, Barkwell asks to cancel the short line.
4. **Column-level permission.** `dockhand_agent` can read every column of `orders` except `ship_to_name`, and `order_lines`.
5. **Seven eval scenarios.** Scoring gains `null_fields`, a list of findings that must be null, because TOML has no null.

Measured while building: with the real embedder, the default 5 knowledge sections found both rules this agent needs for every brand, so it keeps the default (the inventory agent uses 8).

## Consequences

- Phase 2's three agents are built; Phase 3 (permission tiers, approvals, the event stream) is next.
- Any tool that reads `orders` must name its columns; `SELECT *` fails for the agent user.
- An agent that later needs the customer's name (brand support, address problems) needs a deliberate grant and a decision.
- Demo exception numbers changed, because short picks now appear among the other exceptions.
