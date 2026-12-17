# 1. Agent loop

Code: [`src/dockhand/harness/loop.py`](../../src/dockhand/harness/loop.py), with the conversation types in [`conversation.py`](../../src/dockhand/harness/conversation.py). Tests: [`tests/test_agent_loop.py`](../../tests/test_agent_loop.py).

## What it does

A language model on its own only answers. The agent loop turns it into an agent: it gives the model a task, asks what it wants to do next, carries out the tool it asks for, shows it the result, and asks again. It stops when the model gives a final answer, or when the run reaches one of its limits (component 5).

In Dockhand every exception becomes a run of this loop. For a receiving shortage, the model might ask for the ASN, then the receipt, then the brand's rules, and then propose a resolution.

## How it works

`run_agent(model, system, task, tools, context, budget)`:

1. Start the conversation with the task, for example "Investigate EXC-000003". Ask the context manager (component 4) for the system prompt: the agent's instructions plus knowledge retrieved for this task.
2. Send the model the system prompt, **the conversation so far** (a copy the context manager may trim to fit a budget), and the list of tools.
3. The model replies with one action:
   - `FinalAnswer`: the run is done. Return the answer.
   - `ToolCall`: a request to run a tool with some input.
4. For a tool call, look the tool up by name and run it. If no tool has that name, nothing runs and the result says so, marked as an error, so the model can correct itself. If the tool refuses the input (`ToolInputError`, raised by the tool system's validation, component 3), the result is `Invalid input: ...`, also marked as an error.
5. Add the model's request and the tool's result to the conversation. Go back to step 2. Exception: a tool marked `ends_run` that ran without an error finishes the run there, with its result as the answer and the stop reason `handed_off`. The supervisor's routing tools use it (component 10): routing is the whole job.
6. Before every turn the budget (component 5) decides whether the turn runs normally, as a last turn with no tools, or not at all. A run that reaches a limit stops with status `stopped`, a stop reason and a handoff summary.

```mermaid
flowchart TD
    start(["run_agent: task arrives"]) --> conv["Conversation = the task"]
    conv --> ask["Ask the model for the next action<br/>sending system prompt + conversation + tool list"]
    ask --> what{"What did it reply?"}
    what -- "FinalAnswer" --> chk{"Agent's check:<br/>findings match the records?"}
    chk -- "yes, or no check" --> done(["Return: completed, with the answer"])
    chk -- "no: one correction turn" --> fix["Harness note naming the problems"]
    fix --> ask
    chk -- "still no" --> flagged(["Return: completed, check_failed:<br/>the answer, flagged for a person"])
    what -- "ToolCall" --> known{"Is there a tool<br/>with that name?"}
    known -- "yes" --> run["Run the tool"]
    known -- "no" --> refuse["Result: no such tool (error)"]
    run --> append["Add the request and the result to the conversation"]
    refuse --> append
    append --> limit{"Budget: room for another turn?"}
    limit -- "yes" --> ask
    limit -- "no" --> stop(["Return: stopped, with a handoff"])
```

### The conversation grows every turn

The model has no memory between calls, so the loop resends the conversation each time. That is why a long run costs more per turn than a short one: each call carries the history. The context manager (component 4) keeps that copy under a budget; the loop's own conversation is always complete, because it is the run's record.

```mermaid
sequenceDiagram
    participant H as Agent loop
    participant M as Model
    participant T as get_asn
    H->>M: task
    M-->>H: ToolCall get_asn(ASN-000007)
    H->>T: run with {asn_number: ASN-000007}
    T-->>H: 120 expected
    H->>M: task, ToolCall, ToolResult
    M-->>H: FinalAnswer "6 units short, over tolerance"
```

### The pieces

| Name | What it is |
|---|---|
| `UserMessage` | The task the run started with |
| `Summary` | A short account of earlier turns, only in the copy the context manager sends when a conversation is too long |
| `ToolCall` | The model asking for a tool. Only a request until the loop acts on it |
| `ToolResult` | What the tool returned, or why it could not run (`is_error`) |
| `FinalAnswer` | The model saying it is done |
| `Tool` | A name, description and input schema the model sees, and the function the loop runs. Built by the tool system (component 3) |
| `ToolInputError` | Raised by a tool to refuse the model's input; the loop sends the reason back as an error result |
| `HarnessNote` | A message from the harness itself, such as the last-turn warning from the budget, or the problems an answer check found |
| `check` | Optional: plain code that compares a final answer's findings with trusted records before the run ends; one correction turn, then `check_failed` (see [`self-verification.md`](self-verification.md), decision 0036) |
| `Model` | Anything with `next_action(system, conversation, tools, seconds_left)` that returns a `ToolCall` or `FinalAnswer`, and a `calls` list of what each call used |
| `RunResult` | How the run ended (`completed` or `stopped`, with a stop reason and handoff), the answer and any structured findings given with it (scored by evals, see `../evals.md`), the number of turns, the tokens, dollars and seconds used, the full conversation, the system prompt used, the knowledge retrieved and the context manager's per-turn reports |

## Design decisions and tradeoffs

- **Hand-built, no agent framework.** The loop is about 40 lines, so every step can be read and explained. Project 2 rebuilds it with LangGraph for comparison.
- **The loop does not know which model it talks to.** It depends only on the `Model` interface. The Claude Code client (component 2, decision 0003), a future API-key client and the tests' scripted fake all plug in the same way. Without this, the tests would need a real model and CI would cost money.
- **The conversation is Dockhand's own types, not one provider's message format.** Each model client translates it into what its provider expects. This keeps the loop neutral between providers.
- **The model suggests, the loop decides.** A `ToolCall` is data. Nothing runs unless the loop finds a matching tool. Each call is checked before it runs: input validation (3) and permission tiers (7, `07-hooks-and-permissions.md`).
- **The conversation types live in `conversation.py`.** They started in `loop.py` and moved in Phase 2, because the context manager needs them too and the loop uses the context manager. `loop.py` re-exports them, so imports from it keep working.
- **One action per turn.** Each reply is either one tool request or a final answer. Some APIs allow several tool calls at once, which is faster but harder to follow and to govern. One at a time is enough for exception work.
- **Limits live in the budget, not the loop.** The loop asks component 5 before every turn; turn, token, dollar and time limits and the wind-down are in `budgets.py`.
- **Known gaps, filled by later components.** Tool and model failures no longer crash a run: component 6 turns them into error results, retries or a handoff (see `06-error-handling.md`). Every step is recorded in the event stream (component 8, see `08-event-stream.md`). Since component 9 the run's state is saved after every step, and the loop decides each step from the conversation's last entry (a tool call with no result means "run that tool"), so a run can pause for a person and resume later, or carry on after a crash (see `09-state-and-persistence.md`).

## In short

The agent loop asks the model what to do, does it if it is allowed, shows the model the result, and repeats until the model says it is done or runs out of turns. The model never runs anything itself: it only returns a request, and the loop decides. Because the loop talks to any model through one small interface, it can be tested with a scripted fake and switched between providers without changes.
