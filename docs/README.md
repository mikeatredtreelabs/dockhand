# Dockhand documentation

New here? Start with [`architecture.md`](architecture.md), a tour of everything built so far.

| Folder | What goes there |
|---|---|
| [`architecture.md`](architecture.md) | The map: every part, how they connect, the data, Docker, and the safety nets |
| [`harness/`](harness/README.md) | One doc per harness component, numbered 01 to 10 |
| [`agents/`](agents/) | One doc per agent: its instructions, tools and demo runs ([`receiving.md`](agents/receiving.md), [`inventory.md`](agents/inventory.md), [`fulfillment.md`](agents/fulfillment.md), [`supervisor.md`](agents/supervisor.md), [`damage.md`](agents/damage.md), [`billing.md`](agents/billing.md), [`brand-support.md`](agents/brand-support.md), [`briefing.md`](agents/briefing.md)) |
| [`product/`](product/) | The product brief and one doc per major product area ([warehouse simulator](product/warehouse-simulator.md), [accounts and tenancy](product/accounts-and-tenancy.md), [operations console](product/operations-console.md); portal to come) |
| [`decisions/`](decisions/) | Short numbered records of significant decisions and why they were made |
| [`software-factory.md`](software-factory.md) | The spec-to-pull-request workflow: specs as issues, Claude Code builds, CI checks, owner merges |
| [`security.md`](security.md) | The security model: threats, layers of defense and the status of each |
| [`evals.md`](evals.md) | Evals: the real agents run on scenarios with known answers, and scored |
| [`comparison/`](comparison/README.md) | Project 2: each component rebuilt in LangGraph and compared with the hand-built version |

## Conventions

Every component or product-area doc has these sections:

1. **What it does:** in plain words, for someone new to agents.
2. **How it works:** step by step, following the code.
3. **Diagram:** at least one Mermaid diagram (GitHub renders these).
4. **Design decisions and tradeoffs:** what was chosen, what was rejected, and why.
5. **In short:** the whole idea in a few plain sentences.

A doc is updated in the same change as the code it describes, so the docs never fall behind.

Mermaid diagrams are written in fenced code blocks tagged `mermaid`:

````markdown
```mermaid
flowchart LR
    A["Exception"] --> B["Agent run"]
```
````
