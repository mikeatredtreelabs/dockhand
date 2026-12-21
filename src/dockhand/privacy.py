"""Finding personal data in free text: a guardrail on what reaches the agents (decision 0038).

Brands and floor staff write free text, and free text can hold personal data an agent never
needs: a card number, a Social Security number, a bank account, a customer's email address
or phone number. This module finds them with plain rules, no model, so the result is the
same every time and can be tested line by line.

Three places use it:

- The brand portal refuses a question holding a card, Social Security or bank account
  number (SENSITIVE), so it is never stored (api/portal.py).
- Every message is masked when Dockhand loads it for an agent (messages/store.py), so none
  of these reach the model, the run's checkpoints or the event stream. The warehouse's own
  copy stays as it arrived: it is the 3PL's record.
- A drafted brand reply is checked twice: the approval page warns the person about any
  personal data in it (api/console.py), and send_reply refuses one holding SENSITIVE data
  even after approval (tools/brand_support.py).

What it catches, and how it avoids false alarms:

- card: 13 to 19 digits, with spaces, dashes, dots or slashes allowed between them,
  passing the Luhn checksum every card number passes (so most other long numbers, like a
  9-digit tracking number or an amount, are left alone).
- ssn: 123-45-6789 written with dashes (never starting 000, 666 or 9), or 9 digits after
  the words "SSN" or "social security".
- bank: 6 to 17 digits after "bank account", "checking account", "savings account",
  "routing" or "ABA" (a bare "account 123456" is often a customer number, so it is left
  alone), and IBANs that pass their mod-97 check.
- email: name@domain.tld.
- phone: North American numbers written with separators, like 555-201-7788,
  (555) 201-7788 or +1 555 201 7788. Ten digits with no separators are left alone.

Pattern rules miss things (a number spelled out, an address, a name), which is why every
brand reply still waits for a person. Larger companies often use a library such as
Microsoft Presidio or a cloud service for this; either would need the owner's approval.
"""

import re
from dataclasses import dataclass

LABELS = {
    "card": "card number",
    "ssn": "Social Security number",
    "bank": "bank account number",
    "email": "email address",
    "phone": "phone number",
}
# Never needed for any question a 3PL answers: refused at the portal and in a reply
SENSITIVE = frozenset({"card", "ssn", "bank"})

# Each pattern's group 1, when it has one, is the part to mask; otherwise the whole match.
# (?<![\w-]) and (?![\w-]) keep a pattern from starting or ending inside a longer word or
# number, such as ORD-000123.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("card", re.compile(r"(?<![\w-])(\d(?:[ ./-]?\d){12,18})(?![\w-])")),
    ("ssn", re.compile(r"(?<![\w-])((?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4})(?![\w-])")),
    (
        "ssn",
        re.compile(r"\b(?:ssn|social security(?: number| no\.?)?)\W{0,3}(\d{9})\b", re.IGNORECASE),
    ),
    (
        "bank",
        re.compile(
            r"\b(?:(?:bank|checking|savings)\s+(?:account|acct)|routing|aba)"
            r"(?:\s*(?:number|num|no\.?|#))?\s*[:#]?\s*(\d[\d -]{4,19}\d)\b",
            re.IGNORECASE,
        ),
    ),
    ("bank", re.compile(r"\b([A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?)\b")),
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")),
    (
        "phone",
        re.compile(r"(?<![\w-])(?:\+?1[ .-]?)?(?:\(\d{3}\) ?|\d{3}[ .-])\d{3}[ .-]\d{4}(?![\w-])"),
    ),
]

# What an agent sees in place of each finding, for example "[card number removed]"
PLACEHOLDER = re.compile(
    r"\[(card number|Social Security number|bank account number|"
    r"email address|phone number) removed\]"
)


@dataclass(frozen=True)
class Found:
    kind: str  # a key of LABELS
    start: int
    end: int


def _luhn(digits: str) -> bool:
    """The checksum every card number passes: double every second digit from the right."""
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return total % 10 == 0


def _iban_ok(text: str) -> bool:
    """The mod-97 check every IBAN passes."""
    iban = text.replace(" ", "")
    if not 15 <= len(iban) <= 34:
        return False
    moved = iban[4:] + iban[:4]
    number = "".join(str(int(ch, 36)) for ch in moved)
    return int(number) % 97 == 1


def _real(kind: str, text: str) -> bool:
    """Extra checks a match must pass to count."""
    digits = re.sub(r"\D", "", text)
    if kind == "card":
        return 13 <= len(digits) <= 19 and _luhn(digits)
    if kind == "bank" and text[:2].isalpha():
        return _iban_ok(text)
    if kind == "bank":
        return 6 <= len(digits) <= 17
    return True


def find(text: str) -> list[Found]:
    """Every piece of personal data in the text, in order, never overlapping. Where two
    patterns overlap, the one listed first in _PATTERNS wins."""
    found: list[Found] = []
    for kind, pattern in _PATTERNS:
        for match in pattern.finditer(text):
            group = 1 if pattern.groups else 0
            start, end = match.span(group)
            if not _real(kind, text[start:end]):
                continue
            if any(start < f.end and f.start < end for f in found):
                continue
            found.append(Found(kind, start, end))
    return sorted(found, key=lambda f: f.start)


def kinds(text: str) -> set[str]:
    return {f.kind for f in find(text)}


def mask(text: str) -> str:
    """The text with each piece of personal data replaced, for example
    "call 555-201-7788" becomes "call [phone number removed]"."""
    out, last = [], 0
    for f in find(text):
        out += [text[last : f.start], f"[{LABELS[f.kind]} removed]"]
        last = f.end
    out.append(text[last:])
    return "".join(out)


def describe(found_kinds: set[str]) -> str:
    """Plain words for a set of kinds: "a card number and a phone number"."""
    names = [LABELS[k] for k in LABELS if k in found_kinds]
    with_a = [f"an {n}" if n[0] in "aeiou" else f"a {n}" for n in names]
    if len(with_a) <= 1:
        return "".join(with_a)
    return ", ".join(with_a[:-1]) + " and " + with_a[-1]


def warnings(text: str) -> list[str]:
    """What a person approving a reply should check, in plain words. Empty when nothing
    was found."""
    found = kinds(text)
    notes = []
    if found & SENSITIVE:
        notes.append(
            f"The text contains {describe(found & SENSITIVE)}. Never send this to a brand: "
            "reject it. The reply tool also refuses it."
        )
    if found - SENSITIVE:
        notes.append(
            f"The text contains {describe(found - SENSITIVE)}. Check it belongs in this reply."
        )
    if PLACEHOLDER.search(text):
        notes.append(
            "The text repeats a placeholder for personal data removed from the brand's "
            "message. The brand would see the placeholder, not the data."
        )
    return notes
