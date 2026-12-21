# Marketing website

## What it does

The public website explains Dockhand to a 3PL deciding whether to look closer, and leads to the demo request form. Nobody signs in to read it. It has six pages:

| Page | Path | What it says |
|---|---|---|
| Home | `/` | The problem, the eight agents, approvals, with real screenshots |
| How it works | `/how-it-works` | The life of an exception, the four permission tiers, a 3PL's own limits, the audit trail and dashboard |
| For brands | `/for-brands` | The brand portal: stock, orders, invoices, questions answered with a person approving every reply |
| Pricing | `/pricing` | The three plans, read from the database, and how the bill works |
| Security | `/security` | A plain-language version of [security.md](../security.md), including what isn't built yet |
| Built in the open | `/built-in-the-open` | The hand-built engine's ten parts, the evals, links to the code and docs |
| Software factory | `/factory` | The AI agents that help build Dockhand, working live: a board of specs and pull requests, each agent's current step, check results and eval scores, read from GitHub (decision 0040, [software-factory.md](../software-factory.md)) |
| Request a demo | `/request-demo` | The form from step 5 ([demo-requests-and-billing.md](demo-requests-and-billing.md)), now inside the site's frame |

This is Phase 5 step 6 (decision 0025). There is no link to a live demo yet: it is added in step 7, when the demo is deployed.

## How it works

The site lives in the same Next.js app as the console and the portal, in a route group, `web/app/(site)/`. A route group (a folder name in brackets) shares a layout without adding to the address, so the pages are `/pricing`, not `/site/pricing`. Its layout, `web/app/(site)/layout.tsx`, draws the menu, a "Request a demo" button and the footer. Shared pieces (page heading, section, card, screenshot, call to action) are in `web/components/Site.tsx`.

```mermaid
flowchart LR
    V["Visitor"] --> N["Next.js app"]
    N --> S["Website pages<br/>web/app/(site)/<br/>no sign-in"]
    N --> C["Console and portal<br/>sign-in required"]
    S -- "Pricing page" --> P["GET /api/plans"]
    S -- "Request a demo" --> D["POST /api/demo-requests"]
    P --> PUB["Public desk<br/>dockhand_public"]
    D --> PUB
    PUB --> PL[("sales.plans<br/>read only")]
    PUB --> DR[("sales.demo_requests<br/>add only")]
```

Step by step:

1. Every page except Pricing and Request a demo is static: Next.js builds it once, and it calls no API.
2. The Pricing page asks `GET /api/plans` (`src/dockhand/api/plans.py`) for the plans. The API reads them as `dockhand_public`, which may now read `sales.plans` too. The rows are the ones the Billing page charges from (`billing.load_plans`), so the website can't show a price the product doesn't use. If the API is down, the page says the prices could not be loaded.
3. Request a demo works as in step 5.
4. `/` used to send everyone to `/exceptions`. It is now the home page; the menu's "Sign in" leads to the console, and signing in still lands on `/exceptions`.

### Screenshots

The screenshots in `web/public/screenshots/` are of the real console and portal, running on the simulator's invented data, taken at 1280 by 800 pixels at double density. They were captured with headless Microsoft Edge driven by a short script over the browser's debugging protocol (no library added to the project). To fill the queue and get an action waiting for approval, the receiving agent worked one shortage and the damage agent one damage report ($0.27 in all). Retake them when those pages change much.

## Design decisions and tradeoffs

- **Same app, not a separate site.** One build, one server, one Content Security Policy, and the form keeps calling the API on the same site. A separate static site would deploy anywhere but duplicate the styles and need cross-site requests for the form.
- **Prices from the database.** The prices are invented, but they appear in two places (the website and the Billing page). Reading both from `sales.plans` means one change updates both. The cost is that the Pricing page needs the API running; the other pages don't.
- **Real screenshots over drawn ones** (the owner's choice). They show the product as it is, and need retaking when its pages change.
- **Honest copy.** Every company and person shown is invented and the footer says so. There are no customer logos, quotes or numbers. The Pricing page says no payment is taken; the Security page lists what isn't built yet.
- **No live demo link yet** (the owner's choice). A link that leads nowhere would be worse than none; step 7 adds it.

## In short

The website is six public pages in the same Next.js app as the console: what Dockhand does, how the agents and approvals work, what brands get, the price plans, the security model, and how it was built. The prices come from the same table the Billing page uses, through a public endpoint that can only read them. The screenshots are of the real product on invented data. Every page leads to the demo request form; the live demo link arrives with the deployment in step 7.
