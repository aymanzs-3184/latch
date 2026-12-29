"""The non-model cross-check: is the canonical value literally printed in the text layer?

Strict matching only. No fuzzy/edit-distance: a fuzzy match would let a constructed
number pass. If OCR mangles the number, the student confirms it. The bbox shown on the
review screen comes from here, never from the model.
"""

import re
from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from latch.contracts import FIELD_KINDS, BBox, FieldKind, FieldName, PageText

from .normalise import clean

_MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July",
                "August", "September", "October", "November", "December"]  # fmt: skip
_ORD = {1: "st", 2: "nd", 3: "rd", 21: "st", 22: "nd", 23: "rd", 31: "st"}
# A postcode follows a state: "vic 3000", "victoria 3000" (the search text is casefolded).
_STATES = ("vic", "victoria", "nsw", "qld", "sa", "wa", "tas", "nt", "act")
_NOT_AFTER_A_STATE = "".join(f"(?<!{s} )" for s in _STATES)


def renderings(name: FieldName, canonical: str) -> list[str]:
    """Every printed form we accept for a canonical value (deduplicated, stable order).

    money 2686.67 → 2686.67, 2,686.67, $2686.67, $2,686.67 (+ whole-dollar forms if .00).
    date 2024-03-01 → 1/3/2024, 01/03/2024, 1-3-2024, 01.03.2024, 01/03/24, 1 March 2024,
    1st March 2024, 1 Mar 2024, 2024-03-01, …"""
    kind = FIELD_KINDS[name]
    if kind is FieldKind.MONEY:
        return _money_forms(Decimal(canonical))
    if kind is FieldKind.DATE:
        return _date_forms(date.fromisoformat(canonical))
    return [canonical]


def _money_forms(d: Decimal) -> list[str]:
    nums = [f"{d:.2f}", f"{d:,.2f}"]
    if d == d.to_integral_value():
        nums += [f"{d:.0f}", f"{d:,.0f}"]
    return list(dict.fromkeys(nums + [f"${n}" for n in nums]))


def _date_forms(d: date) -> list[str]:
    days = [str(d.day), f"{d.day:02d}"]
    months = [str(d.month), f"{d.month:02d}"]
    years = [str(d.year), f"{d.year % 100:02d}"]
    out = [
        f"{dd}{sep}{mm}{sep}{yy}" for sep in "/-." for dd in days for mm in months for yy in years
    ]
    full, short = _MONTH_NAMES[d.month - 1], _MONTH_NAMES[d.month - 1][:3]
    ordinal = f"{d.day}{_ORD.get(d.day, 'th')}"
    for dd in (str(d.day), f"{d.day:02d}", ordinal):
        for mon in (full, short, "Sept" if d.month == 9 else full):  # noqa: PLR2004
            out += [f"{dd} {mon} {d.year}", f"{dd} {mon}, {d.year}", f"{dd} of {mon} {d.year}"]
    out.append(d.isoformat())
    return list(dict.fromkeys(out))


def _stream(page: PageText) -> tuple[str, list[int]]:
    """Normalised search text and, per char, the index of the word it came from (-1 = gap).
    A lone "$" is glued to a following number so "$ 620" reads "$620"."""
    chars: list[str] = []
    owner: list[int] = []
    for i, w in enumerate(page.words):
        t = clean(w.text).casefold()
        if not t:
            continue
        glue = bool(chars) and chars[-1] == "$" and t[0].isdigit()
        if chars and not glue:
            chars.append(" ")
            owner.append(-1)
        chars.extend(t)
        owner.extend([i] * len(t))
    return "".join(chars), owner


def locate(name: FieldName, canonical: str, pages: Sequence[PageText]) -> tuple[bool, BBox | None]:
    """First page-order occurrence of any rendering of `canonical`, as whole tokens.

    Boundaries: not preceded by a digit or . , / and not followed by a digit or by
    [.,]digit — so "$620.00" does not match inside "$1620.00", and "620" does not match
    inside "620.50". Returns (found, union of the matched words' boxes)."""
    forms = sorted(
        {clean(r).casefold() for r in renderings(name, canonical)}, key=len, reverse=True
    )
    # A bare whole number ("620", printed after a "Rent ($)" label) is the weakest form: the same
    # digits are a list number ("1. Rental provider details" for a $1.00 bond) or a postcode
    # ("VIC 3000" for a $3,000 bond) or a redaction placeholder's number ("[PHONE_1]"). It counts
    # only when it is not glued to a letter, not followed by a full stop and not preceded by a
    # state name; every other form ($, cents, a thousands comma) is specific enough as it is.
    bare = [f for f in forms if f.isdigit()]
    strong = [f for f in forms if not f.isdigit()]
    alternatives = []
    if strong:
        alternatives.append(
            r"(?<![\d.,/])(?:" + "|".join(map(re.escape, strong)) + r")(?![\d]|[.,/]\d)"
        )
    if bare:
        alternatives.append(
            r"(?<![\w.,/])" + _NOT_AFTER_A_STATE
            + r"(?:" + "|".join(map(re.escape, bare)) + r")(?![\d.]|[,/]\d)"
        )  # fmt: skip
    pattern = re.compile("|".join(alternatives))
    for page in pages:
        text, owner = _stream(page)
        if m := pattern.search(text):
            idx = sorted({owner[k] for k in range(m.start(), m.end()) if owner[k] >= 0})
            ws = [page.words[k] for k in idx]
            return True, BBox(
                page=page.page,
                x0=min(w.x0 for w in ws),
                y0=min(w.y0 for w in ws),
                x1=max(w.x1 for w in ws),
                y1=max(w.y1 for w in ws),
            )
    return False, None
