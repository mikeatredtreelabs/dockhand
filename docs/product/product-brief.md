# Dockhand Product Brief

December 4, 2026 · Mike Sagneri

## Overview

Dockhand is a multi-tenant SaaS platform that gives third-party logistics providers (3PLs) a team of AI agents to resolve warehouse exceptions, with people approving the important decisions. It connects to the warehouse management system a 3PL already runs instead of replacing it.

A 3PL stores and ships products for many brands. Its warehouse system handles routine inventory and orders, but the exceptions fall to people: a receipt that does not match its advance ship notice, a short pick, damaged goods, a billing dispute, or a brand asking where its order is. Today that work runs on email, phone calls, and spreadsheets, and it consumes much of a supervisor's day.

Dockhand's agents investigate each exception, propose a resolution, act within limits the 3PL sets, and pause for approval above those limits. Every step is recorded in an audit trail. The product includes a public website, demo requests, a 3PL operations console, a brand portal, and a live demo driven by a simulated warehouse.

Dockhand is also built in the open to show how every part of an AI agent platform works: an agent harness built from scratch, multi-agent orchestration, tool integration through MCP, retrieval over company knowledge, governance, observability, evals, model routing and cost control, multi-tenant security, and a software factory.

## Target Customer

The target customer is a small or mid-sized 3PL that serves many brands from one or a few warehouses and lacks the IT staff to build its own automation. Enterprise 3PLs already buy agent features from their large software vendors, so the opportunity lies with independent operators.

| Role | Who they are | What they need from Dockhand |
| --- | --- | --- |
| Buyer | Owner, COO, or VP of Operations at the 3PL | Lower labor cost per exception, faster answers for brands, proof that the AI is controlled |
| Primary user | Warehouse supervisors and inventory leads | An exceptions queue, quick approvals from any device, clear explanations of each agent decision |
| Primary user | Account managers and billing staff | Fewer routine brand questions, help explaining invoices and resolving disputes |
| Secondary user | Brands that store goods with the 3PL | Self-service answers about inventory, orders, and billing through a portal |

Dockhand is sold to the 3PL as a subscription priced per warehouse, with tiers by monthly volume. Brands never pay Dockhand directly; the portal is part of the service their 3PL provides.

### Tenancy Model

Dockhand has two levels of tenancy. Each 3PL is a tenant with its own users, settings, approval limits, knowledge base, and AI budget. Within each 3PL, every brand is a sub-tenant whose users can see only that brand's inventory, orders, and invoices. No agent working for one 3PL can reach another 3PL's data, and no brand can see another brand's data.

## Core Features

Dockhand's twelve core features are spread across three surfaces: the public website, the 3PL operations console, and the brand portal.

| Feature | What it does | Surface |
| --- | --- | --- |
| Exceptions queue | Lists every open exception, the agent working on it, its status, and its proposed resolution | Operations console |
| Approvals | Shows actions waiting for a person, with the agent's reasoning and evidence; approve or reject from desktop or phone | Operations console |
| Audit trail | Records every agent step, tool call, approval, and the instructions and model version used | Operations console |
| Operations dashboards | Track AI cost by tenant and agent, resolution time, exception volume, and how often people override agents | Operations console |
| Knowledge base | Stores the 3PL's procedures and each brand's handling rules and contract terms, which agents search before acting | Operations console |
| Tenant administration | Manages users, roles, approval limits, which agent actions are enabled, and the monthly AI budget | Operations console |
| Brand portal | Gives each brand its inventory, orders, invoices, and a chat with the brand support agent | Brand portal |
| Warehouse connector | Connects to the 3PL's warehouse system through a standard interface; the demo uses a simulated warehouse system | Platform |
| Warehouse simulator | Generates realistic orders, receipts, shortages, and damage so the demo always has live activity | Platform |
| MCP server | Exposes Dockhand's tools so a 3PL's own AI applications can query inventory and orders under the same permissions | Platform |
| Demo requests and billing | Visitors request a demo; the owner sets up each 3PL; pretend billing shows the subscription (decision 0024) | Website and platform |
| Marketing website | Explains the product, pricing, and security model, with a link to the live demo | Website |

## Agents

Dockhand runs eight agents on one shared harness. They differ only in their instructions, their tools, and their permissions. The supervisor agent receives each new exception and hands it to the right specialist, so no specialist holds more access than its job requires.

| Agent | What it handles | Main tools | Needs approval for |
| --- | --- | --- | --- |
| Supervisor | Classifies each new exception and routes it to a specialist; combines results when an exception spans several areas | `classify_exception`, `assign_agent` | Nothing; it takes no action in the warehouse |
| Receiving | Receipts that do not match the advance ship notice, missing paperwork, unexpected items | `get_asn`, `get_receipt`, `get_brand_rules`, `adjust_expected_qty`, `notify_brand` | Adjustments above the dollar limit; any message to a brand |
| Inventory | Cycle count discrepancies, location errors, low-stock warnings | `get_inventory`, `get_count_history`, `create_adjustment`, `request_recount` | Write-offs and adjustments above the dollar limit |
| Fulfillment | Short picks, orders at risk of missing their ship date, address problems | `get_order`, `find_alternate_stock`, `reallocate_order`, `hold_order` | Splitting or cancelling an order; substitutions |
| Damage and claims | Damaged goods found at receiving or reported by customers | `get_shipment`, `get_photos`, `open_carrier_claim`, `record_damage` | Filing a carrier claim; disposing of goods |
| Billing | Explains invoice charges, checks charges against the brand's contract, drafts responses to disputes | `get_invoice`, `get_rate_card`, `get_activity_log`, `draft_credit` | Any credit or refund |
| Brand support | Answers brands' questions about inventory, orders, and invoices through the portal and email | `get_inventory`, `get_order`, `get_tracking`, `get_invoice`, `escalate` | Nothing for answers; disputes and sensitive requests go to a person |
| Operations briefing | Writes a daily summary for supervisors of open exceptions, risks, and agent performance | `get_open_exceptions`, `get_metrics` | Nothing; it only reads |

The tool names are placeholders for functions Dockhand will implement. The brand support agent is restricted to the requesting brand's data by the harness, not by its instructions, so a cleverly worded question cannot reach another brand's records.

## Governance Model

Every tool an agent can call is assigned to one of four permission tiers, and the harness enforces the tier before the tool runs. Each 3PL sets its own dollar limits and chooses which actions are enabled.

| Tier | Rule | Examples |
| --- | --- | --- |
| Read | Always allowed, within the tenant and brand the run belongs to | Look up an order, an inventory balance, a brand's handling rules |
| Act within limits | Runs automatically when under the 3PL's configured limit, and is logged | An inventory adjustment under the dollar limit; requesting a recount |
| Act with approval | Pauses the run until an authorized person approves or rejects it | A write-off above the limit, a credit to a brand, a carrier claim, any message sent to a brand |
| Forbidden | Never available to any agent | Deleting records, changing user permissions, reaching another tenant's data |

Four further controls apply to every run. Each brand's personal and commercial data is visible only within that brand's scope. Every run records the instructions version, the model used, the tools called, and who approved what. Each run has a limit on turns and cost, and each 3PL has a monthly AI budget. When a limit is reached, the run stops and hands the exception to a person with a summary of what the agent found.

## Phased Build Plan

Dockhand is built in seven phases, and each phase ends with something working that can be demonstrated and explained. The harness components are built in order inside the product, so every component is learned in the context of a real warehouse problem.

```mermaid
flowchart TD
    P0["Phase 0 · Foundation<br/>Repository, docs, CI pipeline, simulated warehouse and data generator"]
    P1["Phase 1 · Working agent<br/>Receiving agent resolves a shortage end to end with three tools<br/>(Components 1 to 3)"]
    P2["Phase 2 · Robust agent<br/>Knowledge retrieval, budgets, error recovery, first evals, two more agents<br/>(Components 4 to 6)"]
    P3["Phase 3 · Governance and observability<br/>Permission tiers, approvals, audit trail, traces, cost dashboard<br/>(Components 7 and 8)"]
    P4["Phase 4 · Multi-agent<br/>Pause and resume for approvals, supervisor routing, all eight agents<br/>(Components 9 and 10)"]
    P5["Phase 5 · SaaS product<br/>Tenants and brands, portal, admin, demo requests, billing, website, public demo"]
    P6["Phase 6 · Platform extras<br/>Model routing, evals that gate releases, MCP server, full software factory"]
    P0 --> P1 --> P2 --> P3 --> P4 --> P5 --> P6
```

The harness comes first, and the full SaaS product comes after the agents work, because the agents are what make the product worth showing.

| Phase | What gets built | Demo at the end |
| --- | --- | --- |
| 0. Foundation | Repository with documentation conventions and Mermaid diagrams; CI pipeline with a basic spec-to-pull-request workflow; simulated warehouse system with a demo 3PL, several invented brands, and a generator for orders, receipts, and exceptions | The warehouse runs on its own and produces exceptions to solve |
| 1. Working agent | Agent loop, model client, and tool system; the receiving agent with `get_asn`, `get_receipt`, and `get_brand_rules` | An agent investigates a receiving shortage and proposes a resolution; the core loop explained line by line |
| 2. Robust agent | Context manager with retrieval over procedures and brand rules; stop conditions and budgets; error handling; a first set of eval scenarios; inventory and fulfillment agents | Agents follow each brand's rules, stay within budget, and recover when a tool fails |
| 3. Governance and observability | Hooks and permission tiers with approval limits; event stream feeding the audit trail, run traces, and the cost dashboard | A large write-off pauses for approval, and every step can be traced and costed |
| 4. Multi-agent | Saved runs that pause and resume; supervisor agent routing to specialists; damage and claims, billing, brand support, and briefing agents | An exception is routed, worked by a specialist, approved hours later from a phone, and completed |
| 5. SaaS product | Two-level tenancy with brand isolation; operations console and brand portal; tenant administration; demo requests and pretend subscription billing; marketing website; public deployment of the demo | A visitor requests a demo, explores the demo 3PL, and asks the brand support agent a question |
| 6. Platform extras | Model routing between fast and strong models; evals that block a release when quality drops; MCP server; the complete software factory pipeline | Cost per exception falls with routing, a bad change is caught by evals, and an outside AI tool queries Dockhand through MCP |

## Scope Limits and Open Decisions

Dockhand is not a warehouse management system. It does not run receiving, picking, or shipping itself; it works alongside the system that does. The demo connects only to Dockhand's own simulated warehouse system, and a connector to a real warehouse system will be built once a 3PL agrees to act as a design partner. All demo data, including brands, products, and customers, is invented.

The following decisions remain open:

- [ ] Choose the programming languages and frameworks for the backend, frontend, and harness
- [ ] Choose the hosting platform and database
- [ ] Choose the model provider or providers, and which models handle routine and complex work
- [ ] Decide which real warehouse system to integrate first
- [ ] Confirm the name is clear of trademark conflicts and secure a domain
- [ ] Identify one or two Atlanta 3PLs to approach as design partners

Mike Sagneri
Red Tree Labs, LLC
