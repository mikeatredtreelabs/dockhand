"""The numbers check on a drafted brand reply, in plain code (decision 0039).

Every record number (ORD-, INV-...), date written as 2026-12-14, code (such as a tracking
number), dollar amount and number of 10 or more in a draft must appear in what the agent
looked up before drafting it.
A number the lookups don't show is one the person approving should check: the model may
have made it up, or copied it from the brand's message without checking it.

It runs when the approval page is opened (api/console.py), from the lookups the event
stream recorded, so it costs nothing and needs no model. It lives apart from the reply
checker agent (agents/reply_check.py) so the web API can use it without the agent code.
It is a heuristic, so it only warns: a number can match by chance, and single-digit
numbers ("2 business days") are never checked.
"""

import json
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Lookup:
    """One thing the agent looked up before drafting: the tool, its input, its output."""

    tool: str
    input: dict
    output: str


# A record's number, such as ORD-000123 or INV-000042
_RECORD = re.compile(r"\b[A-Z]{2,4}-\d{3,}\b")
# A dollar amount, such as $1,234.50
_MONEY = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)")
# A date written as 2026-12-14
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
# A code with letters and at least 6 digits, such as a tracking number 1Z839201734
_CODE = re.compile(r"\b(?=[A-Z0-9]*\d{6})(?=[A-Z0-9]*[A-Z])[A-Z0-9]{8,}\b")
# Any other number; ones under 10 ("2 business days") are too common to check
_NUMBER = re.compile(r"(?<![\w.$-])(\d[\d,]*(?:\.\d+)?)(?![\w-])")


def _value(text: str) -> float | None:
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


# A field the tools give in cents, such as "total_cents": 123450
_CENTS = re.compile(r'"\w*cents"\s*:\s*(\d+)')


def _numbers_in(text: str) -> set[float]:
    """Every number in the lookups as written."""
    return {round(float(m.group()), 2) for m in re.finditer(r"\d+(?:\.\d+)?", text)}


def _dollars_in(text: str) -> set[float]:
    """Every amount in the lookups in dollars: numbers as written, and fields given in
    cents converted. Only cents fields are divided, so $5 never matches a stray 500."""
    return _numbers_in(text) | {round(int(m.group(1)) / 100, 2) for m in _CENTS.finditer(text)}


def unsupported_numbers(draft: str, lookups: list[Lookup]) -> list[str]:
    """The record numbers, codes, amounts and other numbers in a draft that appear nowhere
    in what the agent looked up, in plain words. Empty when every one was found.

    A heuristic, so it only warns: a number can match by chance, and a single-digit number
    is never checked."""
    seen = " ".join(f"{json.dumps(x.input)} {x.output}" for x in lookups)
    seen_upper = seen.upper()
    values, dollars = _numbers_in(seen), _dollars_in(seen)
    problems: list[str] = []
    rest = draft
    for pattern, kind in ((_RECORD, "record number"), (_DATE, "date"), (_CODE, "code")):
        for match in pattern.finditer(draft):
            if match.group() not in seen_upper:
                problems.append(f"{kind} {match.group()}")
        rest = pattern.sub(" ", rest)
    for match in _MONEY.finditer(rest):
        value = _value(match.group(1))
        if value is not None and round(value, 2) not in dollars:
            problems.append(f"amount ${match.group(1)}")
    rest = _MONEY.sub(" ", rest)
    for match in _NUMBER.finditer(rest):
        value = _value(match.group(1))
        if value is not None and value >= 10 and round(value, 2) not in values:
            problems.append(f"number {match.group(1)}")
    return [f"The {p} is not in anything the agent looked up." for p in dict.fromkeys(problems)]
