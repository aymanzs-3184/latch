"""V3 — the value appears inside its own quote.

§4: "catches the right quote with the wrong number; on failure the value becomes PENDING."

V2 proves the quote is real. V3 proves the number was read *from that quote* rather than
attached to it. The two together are what stop a plausible-looking pairing of a genuine passage
and a number from somewhere else — which is the most likely way for a model to be wrong here,
and the hardest kind of error to spot by eye.

Three ways a number can legitimately appear in legal prose, all accepted:

- as digits, with or without a currency symbol and thousands separators: `$900`, `1,000`;
- as `900.00` where the text prints `$900` — a trailing `.00` is the same quantity, and the
  schema requires the decimal form for money;
- as a word: "sixty days", "one month", "ten business days". The Act uses words and digits
  interchangeably across its 28 years, so refusing words would fail correct readings of the
  older versions.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Final

from rulegen.schema import ParamValue, RuleExtraction
from rulegen.verify import CheckResult

NAME = "value appears inside its quote"

# "sixty" -> 60. `word2number` handles the general case; this covers the small numbers the Act
# actually spells out, so the check does not depend on the library being installed for them.
WORDS: Final[dict[str, int]] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "fourteen": 14,
    "fifteen": 15,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "hundred": 100,
}

# Every number in a passage, with optional thousands separators and decimals.
_NUMBER: Final = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> set[Decimal]:
    """Every quantity the passage states, however it is written."""
    found: set[Decimal] = set()
    for match in _NUMBER.finditer(text):
        try:
            found.add(Decimal(match.group().replace(",", "")))
        except InvalidOperation:  # pragma: no cover — the regex cannot produce this
            continue
    lowered = text.lower()
    for word, value in WORDS.items():
        # Word boundaries, so "one" does not match inside "money" or "none".
        if re.search(rf"\b{word}\b", lowered):
            found.add(Decimal(value))
    return found


def check_one(param: ParamValue) -> CheckResult:
    if param.value is None:
        return CheckResult("V3", NAME, "not_applicable", "no value claimed", param.name)
    if param.quote is None:
        return CheckResult("V3", NAME, "failed", "value claimed with no quote", param.name)
    try:
        wanted = Decimal(param.value)
    except InvalidOperation:
        return CheckResult("V3", NAME, "failed", f"not a number: {param.value!r}", param.name)

    stated = numbers_in(param.quote.text)
    if wanted in stated:
        return CheckResult(
            "V3", NAME, "passed", f"{param.value} is stated in the quote", param.name
        )
    return CheckResult(
        "V3",
        NAME,
        "failed",
        f"{param.value} is not in the quote; it states {sorted(str(s) for s in stated)}",
        param.name,
    )


def check(extraction: RuleExtraction) -> list[CheckResult]:
    return [check_one(p) for p in extraction.params]


__all__ = ["NAME", "WORDS", "check", "check_one", "numbers_in"]
