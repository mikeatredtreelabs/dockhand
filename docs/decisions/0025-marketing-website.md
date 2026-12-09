# 0025: Marketing website

- **Status:** Accepted
- **Date:** 2026-12-09

## Context

Phase 5 step 6 is the marketing website: product, pricing (the three plans from decision 0024), the security model, a link to the live demo, and the demo request form. The live demo is deployed in step 7.

## Options considered

| Question | Options | Choice |
|---|---|---|
| Pages beyond Home, Pricing, Security and Request a demo | How it works; For brands; Built in the open | **All three** |
| How to show the product | Real screenshots; drawn mockups; none | **Real screenshots** of the console and portal on invented data |
| The live demo link before step 7 | A placeholder page; send it to Request a demo; leave it out | **Leave it out**; step 7 adds it |

Made while building, without needing a decision:

- **Same Next.js app,** in a route group, `web/app/(site)/`; `/` becomes the home page instead of sending people to `/exceptions`. No new libraries.
- **Prices read from `sales.plans`** through a public `GET /api/plans`, as `dockhand_public`, which gains SELECT on that one table. The website and the Billing page share one source.
- **Screenshots taken with headless Edge** from a script outside the repository, after running two agents to fill the queue ($0.27).
- **No customers, quotes or numbers we can't back.** The footer says everything shown is invented; Pricing says no payment is taken; Security lists what isn't built.

## Consequences

- Visitors land on a home page, not the sign-in page.
- The public desk can now read the plans as well as add demo requests; a test checks it can't change them or read subscriptions.
- The screenshots go stale when the console or portal change and must be retaken by hand.
- Step 7 adds the live demo link.
