# 0022: The brand portal

- **Status:** Accepted
- **Date:** 2026-12-09

## Context

Phase 5 step 3 is the brand portal (decision 0019): each brand's stock, orders, invoices and a chat with the brand support agent. Brand users already exist (role `brand_user`, permission `use_brand_portal`) and the tenant walls already separate brands. Asking a question uses the 3PL's AI budget, and every reply needs a person's approval (decision 0015).

## Options considered

| Question | Options | Choice |
|---|---|---|
| Size | One pull request; two (3a: stock, orders, invoices; 3b: questions) | **Two** |
| Who gets a portal question first | The supervisor, as with emails; straight to brand support | **The supervisor**: a question about an open exception (a damaged delivery) reaches the right specialist; about $0.03 more |
| Cap on questions | 3 open and 10 a day per brand; 1 open and 5 a day; only the monthly budget | **3 open, 10 a day** (at most about $1.50 a day per brand) |

Made while building 3a, without needing a decision:

- **API** in `src/dockhand/api/portal.py` under `/api/portal`, brand users only; every query filters by the user's 3PL and brand, and a login without a brand gets 403.
- **Grants:** `dockhand_web` reads `orders` without `ship_to_name`, `order_lines`, `invoices`, `invoice_lines`, and `credits` without `reason`, `exception_number` or `approval_number`.
- **Walls on line tables:** `order_lines` and `invoice_lines` get row-level security; the web policy requires the parent order or invoice to be visible. Agent and actor users keep `harness_scoped`.
- **Another brand's record answers 404**, like a missing one.
- **Redirects:** brand users go from the console to `/portal`, staff from the portal to the console.
- **Found while building:** step 2a registered the console's router twice (and 2b repeated it for its own). Harmless, since the first copy answers, but removed; a test checks each router is included once.

## Consequences

- Brands can answer "how much do I have", "where is my order" and "what am I billed for" themselves, without an email.
- No model is involved in 3a, so it costs nothing to use.
- 3b will add a database user that can add a message for its own brand only, and the worker will route portal questions.
