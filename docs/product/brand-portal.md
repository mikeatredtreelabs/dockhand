# Brand portal

## What it does

The brand portal is the website a brand's own staff use, for example the team at Kettle Ridge Coffee. They sign in with a brand login (role `brand_user`) and see only their own brand. Step 3a (decision 0022) builds the read-only pages:

- **Stock:** each of the brand's products, units on hand, and on which shelves.
- **Orders:** the newest 200 orders, filterable by status (open, on hold, shipped), each with ship-to city, units, placed and ship-by times. One page per order shows what is in it, when it shipped and was delivered, the carrier and tracking number. The customer's name is never shown or even read.
- **Invoices:** each weekly invoice with what was billed, credited and owed. One page per invoice shows its four charges (receiving, storage, orders, extra units) with quantity, rate and any credit on that line.

Step 3b adds **Questions**: the brand asks the 3PL a question, the supervisor routes it, an agent drafts a reply, a person at the 3PL approves it, and the reply appears in the portal.

## How it works

```mermaid
flowchart LR
    B["Brand user<br/>browser"] --> N["Next.js<br/>/portal/..."]
    N -->|"/api/portal/..."| A["FastAPI<br/>api/portal.py"]
    A -->|"requires use_brand_portal"| A
    A -->|"dockhand_web, scope:<br/>3PL + brand"| DB[("PostgreSQL")]
    DB -->|"web_tenant_wall:<br/>only this brand's rows"| A
    OL["order_lines, invoice_lines"] -.->|"wall through<br/>their order or invoice"| DB
```

1. **Sign-in** is the same as for staff (decision 0019). After signing in, a brand user is sent to `/portal`; staff who open `/portal` are sent to the console, and the API refuses portal calls from staff (only `brand_user` has `use_brand_portal`).
2. **Each request** reads as `dockhand_web`, with the transaction scoped to the user's 3PL and brand (`api/db.py`). Every query also filters by them in its own `WHERE`, so a bug must beat both walls.
3. **Line tables** (`order_lines`, `invoice_lines`) have no 3PL or brand column. Their wall checks that the order or invoice they belong to is visible, so that row's own wall decides.
4. **Columns left out:** the web user is granted `orders` column by column without `ship_to_name`, and `credits` without the agent's reason and the approval number. Asking for them is a permission error, not an empty result.

| Page | Backend call |
|---|---|
| `/portal` | `GET /api/portal/stock` |
| `/portal/orders` | `GET /api/portal/orders?status=` |
| `/portal/orders/ORD-…` | `GET /api/portal/orders/{number}` |
| `/portal/invoices` | `GET /api/portal/invoices` |
| `/portal/invoices/INV-…` | `GET /api/portal/invoices/{number}` |

Another brand's order or invoice answers 404, the same as one that does not exist, so a brand cannot learn which numbers belong to others.

## Design decisions and tradeoffs

- **Brand users only.** Staff already see every brand in the console; keeping the portal to brand users keeps one view per audience. A staff "view as brand" could come with tenant admin.
- **No customer names.** The brand might reasonably see its own customers' names, but nothing in these pages needs them, so the database does not hand them out (least privilege, the same rule as the agents).
- **Credits without reasons.** The reason is the billing agent's working note inside the 3PL; the brand sees the amount and the line. A message to the brand goes through brand support replies, which a person approves.
- **Two pull requests.** 3a is read-only and needs no model; 3b adds the questions, which reach the agents through the worker.

## In short

A brand user signs in and sees their own stock, orders and invoices, nothing else. The database's row-level security keeps each brand to its own rows, including order and invoice lines, which are walled through the order or invoice they belong to, and the web user is never given customers' names or the billing agent's notes.
