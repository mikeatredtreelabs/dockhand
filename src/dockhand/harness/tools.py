"""Component 3: the tool system.

A tool is a function the agent may ask the harness to run, such as looking up an ASN. This
file turns plain Python functions into tools the agent loop can safely run:

- Each tool is described by a `ToolSpec`: a name, a description for the model, the input
  fields it accepts, and the function that does the work.
- Before a tool runs, the model's input is checked against those fields: no missing
  fields, no extra fields, the right types, sensible lengths. Bad input never reaches the
  function; the model is told what was wrong (security rule: validate every tool input).
- Every tool function receives the run's scope (which 3PL, and which brand) from the
  harness. The model cannot supply or change it, and a tool may not even declare an input
  field with those names (security rule: the run's scope comes from the harness).
- What a tool returns is turned into text (JSON) for the model.

A `ToolRegistry` holds the specs. `registry.bind(scope)` gives the agent loop the tools for
one run, each already tied to that run's scope.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from dockhand.harness.conversation import Tool, ToolInputError

FieldType = Literal["string", "integer", "number", "boolean"]

# Input names a tool may never take from the model, because the harness supplies them
SCOPE_FIELDS = frozenset(
    {"threepl_id", "brand_id", "exception_number", "approval_number", "message_number"}
)

# Python types that count as each field type. bool is excluded from the number types,
# because in Python True is also the integer 1.
_PYTHON_TYPES: dict[FieldType, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
}


@dataclass(frozen=True)
class RunScope:
    """Whose data this run may touch, and on whose authority. Set by the harness, never by
    the model."""

    threepl_id: str
    brand_id: str | None = None
    # The exception the run is working. A tool that changes the warehouse can be tied to it,
    # so an agent working one shelf's count cannot correct another shelf (component 7).
    exception_number: str | None = None
    # Set only when a person's approval runs a held call (python -m dockhand.approvals), so
    # what the tool records shows the approval it ran under.
    approval_number: str | None = None
    # The message the supervisor is routing (component 10), so its routing tools can only
    # record a route for that message.
    message_number: str | None = None


@dataclass(frozen=True)
class Field:
    """One input a tool accepts from the model."""

    name: str
    type: FieldType
    description: str
    required: bool = True
    max_length: int | None = None  # strings only
    pattern: str | None = None  # strings only: the whole value must match this regex


# A tool's function: gets the run's scope and the checked input, returns data for the model
Handler = Callable[[RunScope, dict[str, Any]], Any]


@dataclass(frozen=True)
class ToolSpec:
    """Everything the harness needs to know about one tool."""

    name: str
    description: str
    fields: list[Field]
    handler: Handler
    ends_run: bool = False  # a successful call finishes the run (a hand-off, component 10)

    def input_schema(self) -> dict[str, Any]:
        """The accepted input as JSON Schema, the format models and APIs expect."""
        properties: dict[str, Any] = {}
        for f in self.fields:
            prop: dict[str, Any] = {"type": f.type, "description": f.description}
            if f.max_length is not None:
                prop["maxLength"] = f.max_length
            if f.pattern is not None:
                prop["pattern"] = f.pattern
            properties[f.name] = prop
        return {
            "type": "object",
            "properties": properties,
            "required": [f.name for f in self.fields if f.required],
            "additionalProperties": False,
        }


class ToolRegistry:
    """All the tools an agent could use, checked once when they are registered."""

    def __init__(self) -> None:
        self._specs: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._specs:
            raise ValueError(f"A tool named {spec.name!r} is already registered")
        scope_fields = SCOPE_FIELDS & {f.name for f in spec.fields}
        if scope_fields:
            raise ValueError(
                f"Tool {spec.name!r} may not take {sorted(scope_fields)} from the model; "
                "the harness supplies the run's scope"
            )
        self._specs[spec.name] = spec

    def bind(self, scope: RunScope, names: list[str] | None = None) -> list[Tool]:
        """The tools for one run, tied to its scope. `names` picks a subset, in order."""
        chosen = names if names is not None else list(self._specs)
        return [_bind_one(self._specs[name], scope) for name in chosen]


def validate_input(fields: list[Field], tool_input: dict[str, Any]) -> list[str]:
    """Check the model's input against a tool's fields. Returns the problems found."""
    problems = []
    known = {f.name for f in fields}
    for name in sorted(set(tool_input) - known):
        problems.append(f"unexpected field '{name}'")

    for f in fields:
        if f.name not in tool_input:
            if f.required:
                problems.append(f"missing required field '{f.name}'")
            continue
        value = tool_input[f.name]
        is_bool = isinstance(value, bool)
        if not isinstance(value, _PYTHON_TYPES[f.type]) or (is_bool and f.type != "boolean"):
            problems.append(f"'{f.name}' must be of type {f.type}")
            continue
        if f.type == "string":
            if f.max_length is not None and len(value) > f.max_length:
                problems.append(f"'{f.name}' is longer than {f.max_length} characters")
            elif f.pattern is not None and not re.fullmatch(f.pattern, value):
                problems.append(f"'{f.name}' is not in the expected format")
    return problems


def format_result(result: Any) -> str:
    """Turn what a tool returned into text for the model."""
    if isinstance(result, str):
        return result
    # sort_keys keeps the text identical for identical data; default=str handles dates
    return json.dumps(result, sort_keys=True, default=str)


def _bind_one(spec: ToolSpec, scope: RunScope) -> Tool:
    def check(tool_input: dict[str, Any]) -> list[str]:
        return validate_input(spec.fields, tool_input)

    def run(tool_input: dict[str, Any]) -> str:
        # Checked again here, whatever ran before: bad input never reaches the function
        problems = check(tool_input)
        if problems:
            raise ToolInputError("; ".join(problems))
        return format_result(spec.handler(scope, tool_input))

    return Tool(spec.name, spec.description, run, spec.input_schema(), check, spec.ends_run)
