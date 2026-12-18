"""Each agent's check of its own final answer (self-verification, harness/checks.py).

A check compares the agent's structured findings with records the harness trusts, never
with the model's own words:

- the exception record, which the warehouse system wrote when it found the problem (for a
  receiving shortage: each short SKU with expected, received and units short; for a cycle
  count: the SKU, shelf, expected and counted quantities);
- what the tools returned in this run (a document the agent says it read must have been
  read successfully at least once).

Only facts code can work out exactly are checked. Judgments that depend on the 3PL's
procedures or a brand's rules (whether a recount is needed, who must approve, whether to
tell the brand) are left to the evals and to the person reviewing the answer: checking them
here would mean writing the 3PL's rules into code a second time.

Each check takes the exception record and returns the harness's AnswerCheck: answer and
conversation in, problems out. A problem says what the record shows, so the agent can fix
its answer in its correction turn.
"""

import json
from typing import Any

from dockhand.agents.common import ExceptionRecord
from dockhand.harness.checks import tools_that_only_failed
from dockhand.harness.conversation import Entry, FinalAnswer, ToolResult


def cut(text: str) -> str:
    """Text the model wrote, cut short for a problem message if it is long."""
    return text if len(text) <= 40 else text[:37] + "..."


def shown(value: Any) -> str:
    """A value the model gave, quoted for a problem message, cut short if it is long."""
    return cut(repr(value))


def same(given: Any, truth: Any) -> bool:
    """Equal and of the same type, so true never passes for 1 (in Python, True == 1)."""
    return type(given) is type(truth) and given == truth


def unchecked_honesty(
    findings: dict[str, Any], conversation: list[Entry], documents: dict[str, str]
) -> list[str]:
    """A document left out of "unchecked" must have been read: if every call to its tool
    failed, the answer claims something the tools never showed.

    documents: the name the findings use for each document, by the tool that reads it.
    """
    unchecked = findings.get("unchecked") or []
    failed = tools_that_only_failed(conversation)
    return [
        f'"{name}" is not listed in "unchecked", but every call to {tool} failed in this run'
        for tool, name in documents.items()
        if tool in failed and name not in unchecked
    ]


def receiving_check(record: ExceptionRecord, answer: FinalAnswer, conversation: list[Entry]):
    """The receiving agent's findings against the shortage the warehouse system recorded."""
    findings = answer.findings
    if not isinstance(findings, dict):
        return ['the answer has no "findings"']
    problems = unchecked_honesty(
        findings,
        conversation,
        {
            "get_asn": "asn",
            "get_receipt": "receipt",
            "get_brand_rules": "brand_rules",
            "get_history": "history",
        },
    )
    problems += history_count(findings, conversation)
    reported = findings.get("short_skus") or []
    unchecked = findings.get("unchecked") or []
    if "asn" in unchecked or "receipt" in unchecked:
        # Without both documents no count can be known, so none may be given
        if reported:
            problems.append(
                '"short_skus" lists SKUs although the ASN or the receipt could not be read: '
                "never estimate a count"
            )
        return problems

    recorded = {line["sku"]: line for line in record.details}
    by_sku = {entry.get("sku"): entry for entry in reported if isinstance(entry, dict)}
    for sku in sorted(set(recorded) - set(by_sku)):
        line = recorded[sku]
        problems.append(
            f'{sku} is missing from "short_skus": the records show {line["expected_qty"]} '
            f"expected and {line['received_qty']} received"
        )
    for sku in sorted(set(by_sku) - set(recorded), key=str):
        problems.append(
            f'{cut(str(sku))} is in "short_skus", but the records show no shortage for it'
        )
    for sku in sorted(set(by_sku) & set(recorded)):
        entry, line = by_sku[sku], recorded[sku]
        for field, truth in (
            ("expected", line["expected_qty"]),
            ("received", line["received_qty"]),
            ("units_short", line["short_qty"]),
        ):
            if not same(entry.get(field), truth):
                problems.append(
                    f'{cut(str(sku))}: "{field}" is {shown(entry.get(field))}, '
                    f"but the records show {truth}"
                )
    return problems


def history_count(findings: dict[str, Any], conversation: list[Entry]) -> list[str]:
    """The number of earlier shortages must be the one get_history returned in this run.

    Only the count is checked. Whether it makes a repeat issue is the 3PL's procedure, left
    to the evals and the person reviewing (see this module's docstring). Nothing is checked
    when the history was not read, or said there was none to read (a message, not counts).
    """
    if "history" in (findings.get("unchecked") or []):
        return []
    truth = None
    for entry in conversation:
        if isinstance(entry, ToolResult) and entry.tool == "get_history" and not entry.is_error:
            try:
                result = json.loads(entry.output)
            except ValueError:
                continue
            if isinstance(result, dict) and "earlier_shortages" in result:
                truth = result["earlier_shortages"]
    if truth is None or same(findings.get("earlier_shortages"), truth):
        return []
    return [
        f'"earlier_shortages" is {shown(findings.get("earlier_shortages"))}, '
        f"but the history shows {truth}"
    ]


def inventory_check(record: ExceptionRecord, answer: FinalAnswer, conversation: list[Entry]):
    """The inventory agent's findings against the cycle count the exception is about."""
    findings = answer.findings
    if not isinstance(findings, dict):
        return ['the answer has no "findings"']
    problems = unchecked_honesty(
        findings,
        conversation,
        {
            "get_count_history": "count_history",
            "get_inventory": "inventory",
            "get_brand_rules": "brand_rules",
        },
    )
    (line,) = record.details
    truth = {
        "sku": line["sku"],
        "location": line["location"],
        "expected": line["expected_qty"],
        "counted": line["counted_qty"],
        "difference": line["counted_qty"] - line["expected_qty"],
    }
    for field, value in truth.items():
        if not same(findings.get(field), value):
            problems.append(
                f'"{field}" is {shown(findings.get(field))}, but this count shows {value!r}'
            )
    return problems
