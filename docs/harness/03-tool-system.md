# 3. Tool system

Code: [`src/dockhand/harness/tools.py`](../../src/dockhand/harness/tools.py). Tests: [`tests/test_tools.py`](../../tests/test_tools.py).

## What it does

Tools are how an agent gets anything done: looking up an ASN, reading a brand's rules, and later making adjustments. The model only *asks* for a tool. The tool system decides whether the request is acceptable and runs it safely.

It does four things:

1. **Describes each tool** to the model: name, purpose, and exactly which inputs it accepts.
2. **Checks the model's input** before anything runs. Missing fields, extra fields, wrong types, values that are too long or in the wrong format are all refused, and the model is told what was wrong.
3. **Supplies the run's scope.** Every tool function receives which 3PL (and which brand) the run belongs to, straight from the harness. The model cannot supply or change it.
4. **Formats results** as text (JSON) for the model.

## How it works

A tool is written as a `ToolSpec`:

```python
ToolSpec(
    name="get_asn",
    description="Get an ASN: what the supplier said was shipped",
    fields=[Field("asn_number", "string", "The ASN number", pattern=r"ASN-\d{6}")],
    handler=get_asn,  # def get_asn(scope: RunScope, tool_input: dict) -> data
)
```

1. **Register.** `ToolRegistry.register(spec)` refuses duplicate names, and refuses any tool that declares an input field called `threepl_id`, `brand_id`, `exception_number`, `approval_number` or `message_number`. Those come from the harness only: the run's scope also names the exception being worked, so an acting tool can tie its change to it; when a person's approval runs a held call, the approval number (component 7); and for the supervisor, the message it is routing, so its routing tools can only record a route for that message (component 10). A spec can also be marked `ends_run`: when it works, the loop ends the run (component 10).
2. **Bind to a run.** When a run starts, `registry.bind(RunScope(threepl_id, brand_id))` returns the loop's `Tool` objects. Each one carries the input schema for the model and a `run` function tied to that scope.
3. **Run.** When the model asks for a tool, `run`:
   - checks the input with `validate_input` (unknown fields, required fields, types, `max_length`, `pattern`);
   - if anything is wrong, raises `ToolInputError`. The loop turns that into an error result (`Invalid input: ...`) for the model, and the handler never runs;
   - otherwise calls the handler with the **harness's** scope and the checked input;
   - turns the handler's return value into JSON text with `format_result`.

```mermaid
flowchart TD
    req["Model asks: get_asn {asn_number, ...}"] --> known{"Tool exists<br/>in this run?"}
    known -- no --> e1["Error result: no such tool"]
    known -- yes --> valid{"Input matches<br/>the tool's fields?"}
    valid -- no --> e2["Error result: Invalid input: ...<br/>handler never runs"]
    valid -- yes --> handler["handler(scope from the harness, checked input)"]
    handler --> fmt["Result as JSON text"]
    e1 --> back["Back to the model"]
    e2 --> back
    fmt --> back
```

### Where the scope comes from

```mermaid
flowchart LR
    start["Run starts for EXC-000003<br/>harness knows: red-clay / kettle-ridge"] --> bind["registry.bind(RunScope)"]
    bind --> tool["Bound tool"]
    model["Model input: only asn_number<br/>(brand_id would be refused)"] --> tool
    tool --> handler["handler(scope, input)<br/>queries filter by the run's scope"]
```

## Design decisions and tradeoffs

- **A small hand-written validator, not a JSON Schema library.** A library would need approval (AGENTS.md) and would hide the rules. Tool inputs are simple (strings, numbers, true/false), so about 25 lines cover them, and the rules are easy to read. `ToolSpec.input_schema()` still produces standard JSON Schema for the model, and later for the API-key client and the MCP server.
- **Extra fields are refused, not ignored.** If the model sends `brand_id` to a tool that does not take it, that is either a mistake or an attempt to widen the scope. Either way, nothing runs and the model is told.
- **Scope is impossible to pass, not just ignored.** A tool cannot even declare `threepl_id`, `brand_id`, `exception_number`, `approval_number` or `message_number` as inputs. The registry refuses it when the tool is registered, so the mistake is caught before any run.
- **Bad input goes back to the model as an error.** Crashing the run would waste the investigation; the model can usually fix its input. This needed one small addition to the loop: it catches `ToolInputError` (component 1 doc).
- **Validation is in code, not in the prompt.** The schema is shown to the model so it can get the input right, but nothing depends on it doing so.
- **Results are JSON with sorted keys.** The same data always gives the same text, which keeps tests and later evals repeatable.
- **What this does not do.** It does not check whether a tool is *allowed*: that is the permission hook (component 7, `07-hooks-and-permissions.md`), which runs a tool's input check (`Tool.check`) first, so a value is only measured from valid input. Errors inside a handler, such as the database being down, are handled by component 6 (`06-error-handling.md`). Scope is enforced by each handler's queries, and later also by the database itself (row-level security, Phase 5).

## In short

The tool system turns plain Python functions into tools the agent can use safely. Each tool says exactly what input it accepts; anything else is refused before the function runs, and the model is told why. The 3PL and brand a tool works on always come from the run, never from the model, so a confused or manipulated model cannot reach another tenant's data through a tool's inputs.
