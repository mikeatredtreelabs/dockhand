# 4. Context manager

Code: [`src/dockhand/harness/context.py`](../../src/dockhand/harness/context.py), with the knowledge base in [`src/dockhand/knowledge/`](../../src/dockhand/knowledge/) and embeddings in [`src/dockhand/harness/embeddings.py`](../../src/dockhand/harness/embeddings.py). Tests: [`tests/test_context.py`](../../tests/test_context.py), [`tests/test_knowledge.py`](../../tests/test_knowledge.py).

## What it does

The model remembers nothing between calls. Before every turn, the harness hands it a complete package to read: who it is, the rules it must follow, the tools it has, and what has happened so far. The context manager decides what goes in that package.

Before it existed, the model client sent *everything, every turn*. That worked for a 4-turn run, but it breaks down as Dockhand grows:

- **Cost grows with every turn.** Turn 10 resends turns 1 to 9.
- **Rules outgrow a text field.** Each brand's rules were one short paragraph in the `brands` table. Real brands have pages of rules, and the 3PL has its own written procedures. They cannot all go into every prompt.
- **There is a hard ceiling.** The model can only read so much at once (its *context window*).

It has three jobs:

1. **Assemble the system prompt** from the agent's instructions and knowledge retrieved for this run: the 3PL's procedures and this brand's rules. The instructions come from the agent's prompt file (`agents/prompts/<agent>.md`, decision 0029, see `../agents/prompt-files.md`), written once for any 3PL; the 3PL's name is filled in from its own record before the run starts (`instructions_for` in `agents/common.py`, decision 0028).
2. **Keep the package under a token budget**, shrinking the oldest, bulkiest parts first.
3. **Report what it did** each turn: how big the context was and what was shrunk.

```mermaid
flowchart TB
    L["Agent loop<br/>(component 1)"] -->|"asks for the package,<br/>passing the full conversation"| CM["Context manager<br/>(component 4)"]
    CM -->|"searches, once per run:<br/>task text + run's 3PL and brand"| KB[("Knowledge base<br/>procedures and brand rules")]
    KB -->|"the closest few chunks"| CM
    CM -->|"system prompt +<br/>trimmed copy of the conversation"| MC["Model client<br/>(component 2)"]
    MC --> C["Claude"]
    C -->|"next action"| L
```

The knowledge base never starts anything. It is two database tables. The context manager *asks* it, once, at the start of a run.

## How it works

### One run, step by step

1. The loop starts a run with the task, for example "Investigate exception EXC-000001...". The shared runner has already added the warehouse's date and time to its end, read from the warehouse's clock, so the model never judges a deadline by its own idea of today (`agents/clock.py`, decision 0032). The knowledge search uses the task without that sentence.
2. Before the first model call, the loop calls `context.system_prompt(instructions, task)`. The context manager calls its `retrieve` function with the task text, gets back the most relevant snippets, and builds the system prompt: the instructions, then a `## Knowledge for this run` section with each snippet fenced in `<knowledge source="...">` tags. The loop records the labels (the `knowledge_retrieved` event, and the run's saved state) so the answer's cited sources can be checked against them (decision 0042).
3. Every turn, the loop calls `context.conversation_for_model(...)`. It gets back a *copy* of the conversation that fits the budget, and sends that to the model.
4. The loop keeps its own conversation complete. That is the run's record; the audit trail (Phase 3) and saved runs (Phase 4) are built from it.

```mermaid
sequenceDiagram
    participant H as Agent loop
    participant CM as Context manager
    participant KB as Knowledge base
    participant M as Model
    H->>CM: system_prompt(instructions, task)
    CM->>KB: search(task) within the run's 3PL and brand
    KB-->>CM: closest chunks
    CM-->>H: instructions + knowledge section
    loop every turn
        H->>CM: conversation_for_model(full conversation)
        CM-->>H: copy, trimmed to the budget if needed
        H->>M: system prompt + copy
        M-->>H: next action
    end
```

### Retrieval (RAG)

*RAG* (retrieval-augmented generation) means searching your own documents before asking the model, and including the best matches. Searching by meaning, not exact words, takes an **embedding model**. It turns a piece of text into a list of numbers (a *vector*) so that texts with similar meaning get similar vectors. "Fewer units arrived than the ASN said" and "receiving shortage" share no words, but their vectors are close.

Dockhand uses a small open-source model, `BAAI/bge-small-en-v1.5`, running on this machine through the `fastembed` library ([decision 0004](../decisions/0004-embeddings-local-model.md)). Each vector has 384 numbers. PostgreSQL's **pgvector** extension stores them in a `vector(384)` column and compares them with the `<=>` operator (cosine distance: 0 means the same meaning, bigger means less related).

```mermaid
flowchart TB
    subgraph Load["Load (setup)"]
        D["Procedure or<br/>brand rules document"] --> S["Split at ## headings<br/>(one chunk per section)"]
        S --> E1["Embedding model:<br/>title + heading + text"]
        E1 --> DB[("knowledge.chunks:<br/>text, vector,<br/>3PL, brand, model")]
    end
    subgraph Search["Search (each run)"]
        Q["Task text"] --> E2["Same embedding model"]
        E2 --> SQL["SQL: this 3PL only,<br/>procedures + this brand,<br/>closest vectors first"]
        SQL --> P["Top chunks: 5 by default,<br/>set per agent (inventory: 8)"]
    end
    DB -.-> SQL
```

- **Loading** (`uv run python -m dockhand.knowledge --reset`) splits each document at its `## ` headings, so each chunk is about one thing (shortages, storage, damage). Long sections are split again at blank lines. The title and heading are embedded with the text, so a chunk that only says "report within one business day" is still found by a search about shortages. Loading writes, so it uses the development database user.
- **Searching** (`KnowledgeBase.search`) embeds the task and runs one constant SQL query with the scope as parameters:

```sql
WHERE c.threepl_id = %s
  AND (%s::text IS NULL OR c.brand_id IS NULL OR c.brand_id = %s)
  AND c.embedding_model = %s
ORDER BY c.embedding <=> %s::vector
LIMIT %s
```

A brand's run sees the 3PL's procedures (`brand_id IS NULL`) and its own brand's rules. A 3PL-wide run sees every brand of that 3PL. Searching runs as the read-only `dockhand_agent` user.

**The filter has to be in the SQL.** Kettle Ridge's and Switchgrass's shortage rules are only 0.158 apart: they mean almost the same thing. A search by meaning alone would hand one brand's rule to the other's run. The `WHERE` clause rules other brands out before any distance is compared, and the agent's database user cannot change it.

The harness itself does not know about the knowledge base. The context manager is given a `Retriever`: a function from task text to snippets, built by `KnowledgeBase.retriever(scope)` with the scope fixed by the harness when the run starts, just as tools are bound to a scope (component 3).

### Staying under the budget

Every turn, the context manager estimates the package's size and shrinks it only if needed, cheapest step first.

```mermaid
flowchart TB
    B["Build the copy:<br/>system prompt + tools + conversation"] --> C1{"Fits the<br/>budget?"}
    C1 -->|yes| SEND["Send"]
    C1 -->|no| TR["Step a: replace old tool results<br/>with a short note, oldest first"]
    TR --> C2{"Fits now?"}
    C2 -->|yes| SEND
    C2 -->|no| SUM["Step b: replace the older turns<br/>with one summary (a model call)"]
    SUM --> C3{"Fits now?"}
    C3 -->|yes| SEND
    C3 -->|no| OVER["Send anyway,<br/>report over budget"]
```

- **Measuring.** Models count text in *tokens*, roughly three quarters of a word. No exact counter for Claude is available through the subscription, so the harness estimates four characters per token, and adds the size of the tool list, which is also sent every turn.
- **Step a: trim.** An old tool result becomes: `[Removed to save space: this earlier result is no longer shown. Call the tool again if you need it.]` The model still sees that the call happened. It costs no model call. It stops as soon as the copy fits.
- **Step b: summarize.** If trimming is not enough, everything between the task and the recent turns is replaced by one `Summary` entry, written by a separate model call (`model_summarizer`: the same model, no tools, told to keep every number exactly). The summary is kept and reused on later turns, so it is not rewritten every turn.
- **Never shrunk:** the system prompt, the task, and the **latest three tool calls with their results** (`keep_recent_results`).
- **Still too big?** It is sent anyway and the turn's report says `over_budget`. Stopping a run that is over its limits is the job of stop conditions and budgets (component 5).

### What a run reports

`run_agent` returns the system prompt the model actually read, the snippets retrieved, and one `ContextReport` per turn. The receiving agent's command line prints them:

```
Knowledge retrieved:
   Kettle Ridge Coffee: handling rules > Receiving shortages
   Receiving shortages and overages > When this procedure applies
   ...
Context per turn (estimated tokens):
   turn 1: 1,299 full, 1,299 sent
   ...
```

## Design decisions and tradeoffs

- **Retrieve once, at the start, rather than give the model a search tool.** Fetching up front guarantees the brand's rules are in front of the model, instead of depending on it remembering to look. A `search_knowledge` tool can be added later for agents that need to dig further.
- **Instructions are the same for every 3PL; what differs comes from data.** An agent's instructions describe its job, never a particular 3PL: the 3PL's name is a blank (`{threepl_name}`) filled in from the `threepls` table when a run starts, and its procedures and limits come from its knowledge base and settings. So one agent serves every tenant, and a new 3PL needs no code change (decision 0028). One business number is still in an agent's instructions: the damage agent's $50 minimum carrier claim, to be moved into the procedure once the damage evals can be rerun (decision 0028).
- **The context manager changes a copy, never the record.** Trimming the record would destroy evidence the audit trail needs.
- **How many sections each agent retrieves is its own setting.** The receiving agent's rules fit in 5 sections. The inventory agent's are spread over three documents (when to recount, who approves, the brand's rule), and with 5 it missed the approval rule for two of three brands, so it retrieves 8 (decision 0008). The fulfillment agent was measured too: 5 was enough for every brand (decision 0009). Raising the default for every agent would have cost tokens for no reason. The task text matters as much as the number: it is the search query, so an agent's task names what it must decide.
- **Keep the latest three results whole.** The first version protected only the latest result. Testing it live with a deliberately tiny budget (1,500 tokens), the agent got stuck: the context manager trimmed the ASN, the agent fetched it again, the context manager trimmed it again, until the run hit its 10-turn limit, at $0.51 API-equivalent for no answer. Results the agent is still working with must not be trimmed. With the fix, the same run finished in 4 turns.
- **Send over-budget packages instead of failing.** Refusing to call the model would end the run with no answer. Reporting it, and leaving the decision to the budget rules (component 5), keeps each component to one job.
- **Prompt protocol and tool list stay in the model client.** How to describe tools and actions depends on the provider. With the regular API, tool calling is built in and the protocol text is not needed. So the context manager builds the *agent's* part of the system prompt, and the model client adds the provider's part.
- **Knowledge is fenced and labelled.** Unlike tool results, knowledge is meant to be followed, since the 3PL wrote it. It is still fenced in tags, a closing tag inside a snippet is removed, and the agent is told to name the source of any rule that decides the outcome, copied exactly from its label. Since decision 0042 the six agents that search also list those labels in their findings' `sources`, and the harness checks each one was among the excerpts the run was given ([self-verification](self-verification.md)). The labels are saved with the run's state, so a resumed run is checked against what it was given at the start. Whoever can edit the knowledge base can steer the agent, so editing will be limited to 3PL administrators (Phase 5), and permission tiers (component 7) apply whatever the agent is told.
- **A rough token estimate, with headroom.** An exact count needs the provider's tokenizer. Four characters per token is close enough for a budget. Claude Code reports the real counts after each call, which can be compared later.
- **The conversation types moved to `conversation.py`.** The context manager and the loop both need them, and the loop now uses the context manager. `loop.py` still re-exports them, so older imports keep working.
- **No vector index yet.** With 29 chunks, comparing the query with every chunk takes under a millisecond (0.5 ms measured). An HNSW index becomes worth it at tens of thousands of chunks.
- **Vectors remember their model.** Each chunk stores which model made its vector, and searches only compare vectors from the same model. Switching models means reloading, not mixing.

## Demo runs

Same warehouse as the Phase 1 demo (`--reset --seed 42 --steps 72`), knowledge loaded, Sonnet through the subscription:

| Run | Knowledge retrieved | Context | Outcome |
|---|---|---|---|
| EXC-000001, Kettle Ridge, default budget | Kettle Ridge shortage rules, four sections of the receiving procedure | 1.3K to 1.6K tokens, nothing trimmed | Same answer as Phase 1 (decaf 3 short, 5%, $21.60, report within one business day), now citing sources. It also checked the new recount rule and found no recount needed (5% and $21.60 are under 10% and $250) |
| EXC-000002, Switchgrass, budget 1,500 | Switchgrass shortage rules, four sections of the receiving procedure | Over budget from turn 3; nothing it was allowed to trim | Completed in 4 turns. **New behaviour from knowledge:** a second-person recount first (tent 10.71% short, $378 total), no adjustment until Switchgrass confirms in writing, and the ASN can stay open up to 14 days |

The Phase 1 agent could not have proposed the recount: that rule exists only in the warehouse's written procedure.

## In short

The context manager decides what the model reads on each turn. At the start of a run it searches the knowledge base by meaning for the procedures and brand rules that fit the task, with the brand filter in the SQL so one brand's run can never see another's rules, and puts them in the agent's instructions. Every turn it estimates the size of what will be sent and, if it is too big, trims old tool results and then summarizes older turns, without touching the latest results or the run's own record.
