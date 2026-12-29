"""Printed string → canonical value (see `latch.contracts.canonical`). Deterministic.

Each function returns None when it can't be SURE, never a best guess. A None lowers the
field's agreement, which sends it to the student to confirm.
"""

import re
import unicodedata
from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from latch.contracts import (
    BondLodgement,
    DurationUnit,
    RentPeriod,
    canonical_duration,
    to_money,
)

MONTHS: dict[str, int] = {
    **{m: i for i, m in enumerate(
        ["january", "february", "march", "april", "may", "june", "july",
         "august", "september", "october", "november", "december"], start=1)},
    **{m: i for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"],
        start=1)},
    "sept": 9,
}  # fmt: skip

# Unicode hyphens, figure/en/em dashes and the minus sign → ASCII "-".
_DASHES = dict.fromkeys([0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2212], "-")

# One amount: "2,686.67" | "2686.67" | "620" | "620.5". Commas must be real thousands groups.
# Not part of a longer number or word ("1st", "3000a", "1.2.3").
_AMOUNT = re.compile(r"(?<![\w.,])(\d{1,3}(?:,\d{3})+|\d+)(\.\d{1,2})?(?![\w,]|\.\d)")
_CURRENCY = re.compile(r"\b(?:AUD|A\$)|\$", re.IGNORECASE)

_NUMERIC_DATE = re.compile(r"(\d{1,2})([/.-])(\d{1,2})\2(\d{4}|\d{2})")
_ISO_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_WORD_DATE = re.compile(
    r"(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+)?"  # optional weekday
    r"(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([a-z]+)\.?,?\s+(\d{4})"
)


def clean(s: str) -> str:
    """NFKC, unify dashes, collapse whitespace, strip."""
    return " ".join(unicodedata.normalize("NFKC", s).translate(_DASHES).split())


def money(printed: str) -> str | None:
    """'$2,686.67' | '2686.67 per month' | 'AUD 620' → '2686.67' / '620.00' (dollars, 2dp).

    Rejects ranges ('600-650'), more than one amount, and words ('six hundred')."""
    s = _CURRENCY.sub(" ", clean(printed))
    hits = _AMOUNT.findall(s)
    if len(hits) != 1:
        return None
    whole, frac = hits[0]
    return f"{to_money(whole.replace(',', '') + (frac or '')):.2f}"


def has_currency(printed: str) -> bool:
    """True if a '$', 'A$' or 'AUD' is printed: the text states an amount of money."""
    return _CURRENCY.search(clean(printed)) is not None


def au_date(printed: str) -> str | None:
    """Day-first ALWAYS → ISO 'YYYY-MM-DD'. Accepts '1/3/2024', '01-03-2024', '01.03.24'
    (2-digit years → 20xx), '1 March 2024', '1st Mar 2024', 'Friday, 1 March 2024', and ISO
    '2024-03-01'. The whole string must be one date. Rejects impossible dates."""
    s = clean(printed).casefold()
    try:
        if m := _ISO_DATE.fullmatch(s):
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        if m := _NUMERIC_DATE.fullmatch(s):
            y = int(m[4]) + (2000 if len(m[4]) == 2 else 0)  # noqa: PLR2004
            return date(y, int(m[3]), int(m[1])).isoformat()
        if (m := _WORD_DATE.fullmatch(s)) and m[2] in MONTHS:
            return date(int(m[3]), MONTHS[m[2]], int(m[1])).isoformat()
    except ValueError:  # 31/2/2024 and friends
        return None
    return None


def period(v: str | None) -> str | None:
    """Model's rent_period enum → canonical RentPeriod value. 'unknown'/None → None."""
    if v is None or v == "unknown":
        return None
    try:
        return RentPeriod(v).value
    except ValueError:
        return None


# --- durations ("every six months", "30 days' written notice", "quarterly") -------------

_NUMBER_WORDS: dict[str, int] = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "fourteen": 14, "twenty": 20, "thirty": 30, "sixty": 60, "ninety": 90,
}  # fmt: skip
# unit word -> (unit, how many of that unit one of these is)
_UNIT_WORDS: dict[str, tuple[DurationUnit, int]] = {
    "day": (DurationUnit.DAY, 1),
    "week": (DurationUnit.WEEK, 1),
    "fortnight": (DurationUnit.WEEK, 2),
    "month": (DurationUnit.MONTH, 1),
    "year": (DurationUnit.YEAR, 1),
}
# One-word frequencies ("increased quarterly"), read as "every 1 ...".
_ADVERBS: dict[str, tuple[int, DurationUnit]] = {
    "daily": (1, DurationUnit.DAY),
    "weekly": (1, DurationUnit.WEEK),
    "fortnightly": (2, DurationUnit.WEEK),
    "monthly": (1, DurationUnit.MONTH),
    "quarterly": (3, DurationUnit.MONTH),
    "annually": (1, DurationUnit.YEAR),
    "yearly": (1, DurationUnit.YEAR),
}
_NUMBER = "|".join([r"\d+", *sorted(_NUMBER_WORDS, key=len, reverse=True)])
_DURATION = re.compile(
    rf"\b({_NUMBER})[\s-]*(?:calendar\s+|clear\s+)?(day|week|fortnight|month|year)s?\b"
)
_ADVERB = re.compile(r"\b(" + "|".join(_ADVERBS) + r")\b")
_EVERY_ONE = re.compile(r"\b(?:every|each)\s+(day|week|fortnight|month|year)\b")  # "every month"
_ANY_TIME = re.compile(r"\bany\s*time\b")
_BUSINESS = re.compile(r"\bbusiness\s+days?\b")


def duration(printed: str) -> str | None:
    """'every six months' -> '6 months'; "30 days' written notice" -> '30 days';
    'first 6 weeks' -> '6 weeks'; 'quarterly' -> '3 months'; 'a fortnight' -> '2 weeks';
    'at any time' -> '0 days'.

    Exactly one duration must be printed: 'every 6 months with 30 days notice' is two and
    gives None (the model is asked for each separately). Business days give None: they are
    not a fixed number of calendar days."""
    s = clean(printed).casefold()
    if _BUSINESS.search(s):
        return None
    found: list[tuple[int, DurationUnit]] = []
    for m in _DURATION.finditer(s):
        word = m[1]
        number = int(word) if word.isdigit() else _NUMBER_WORDS[word]
        unit, size = _UNIT_WORDS[m[2]]
        found.append((number * size, unit))
    for m in _EVERY_ONE.finditer(s):
        unit, size = _UNIT_WORDS[m[1]]
        found.append((size, unit))
    if not found:
        found = [_ADVERBS[m[1]] for m in _ADVERB.finditer(s)]
    if not found and _ANY_TIME.search(s):
        found = [(0, DurationUnit.DAY)]
    if len(found) != 1:
        return None
    number, unit = found[0]
    return canonical_duration(f"{number} {unit.value}")


def bond_lodgement(v: str | None) -> str | None:
    """Model's bond_lodgement enum -> canonical BondLodgement value. 'not_stated'/None -> None."""
    if v is None or v == "not_stated":
        return None
    try:
        return BondLodgement(v).value
    except ValueError:
        return None


def money_total(printed: Sequence[str | None]) -> str | None:
    """Several printed amounts -> their sum in dollars, canonical: ['$600', '$500'] -> '1100.00'.

    An empty list -> None (nothing printed). If any amount can't be read the total is None,
    so a half-read list never passes for the whole."""
    if not printed:
        return None
    total = Decimal(0)
    for p in printed:
        one = None if p is None else money(p)
        if one is None:
            return None
        total += Decimal(one)
    return f"{to_money(total):.2f}"
