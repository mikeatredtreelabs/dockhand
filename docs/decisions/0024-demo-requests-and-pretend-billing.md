# 0024: Demo requests and pretend billing

- **Status:** Accepted
- **Date:** 2026-12-09

## Context

Phase 5 step 5 was "sign-up and billing": creating a 3PL tenant and managing its subscription (decision 0019 left payments to this step: Stripe in test mode or pretend billing). The owner will not run Dockhand as a real service people can sign up for; visitors can request a demo instead.

## Options considered

| Question | Options | Choice |
|---|---|---|
| Payments | Stripe in test mode; pretend billing | **Pretend billing**: no payment provider, no secrets |
| Getting in | Self-service sign-up; request a demo | **Request a demo**; the owner sets up a 3PL by hand |
| Where the owner handles requests | The command line; a Dockhand staff role and page | **Command line**: no cross-tenant role, request data stays off the web app |
| How much billing to show | Plan, usage and invoices; plan and usage | **Plan, usage and invoices**, with choosing next month's plan |
| Prices (invented) | Three tiers; two tiers | **Three:** Starter $499 / 300 exceptions, Growth $999 / 1,000, Scale $1,999 / 3,000, per warehouse a month; $1.50 per extra exception |

Made while building, without needing a decision:

- **A `sales` schema** for Dockhand's own business with 3PLs: `demo_requests`, `plans`, `subscriptions`. Only its own reset drops it.
- **A public request desk,** `dockhand_public`: adds a request, reads only arrival times (for its policy's limit of 30 an hour, from everyone together), nothing else. A hidden form field catches simple bots.
- **Setup is one transaction** and starts the 3PL cautious: $5 a month, every action asking a person, a $200 limit, the Starter plan, an admin with a temporary password.
- **Usage is exceptions worked by agents,** distinct `EXC-` numbers in the run ledger by month (UTC).
- **A plan change starts on the first of next month,** so invoices never change once their month begins. Invoices are worked out, not stored. The admin can't change the number of warehouses.

## Consequences

- Nobody can create a tenant without the owner. The demo flow is: request, owner sets up, admin signs in with a temporary password.
- The Billing page explains the pricing without any payment code to secure.
- 3PLs set up by hand live in the warehouse schema and disappear on a warehouse reset, like the rest of the demo data.
- Phase 5's demo line changes from "a visitor signs up" to "a visitor requests a demo".
