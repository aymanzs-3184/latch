"""Era boundaries and the renter/tenant vocabulary map. See docs/plans/legal.md (L1).

`classifier`, `corpus`, `retrieval` and `report` import from here, so the public names
below are a contract: **additive changes only**.

Why this exists: the *Residential Tenancies Amendment Act 2018* renamed the parties on
29 March 2021 (Act version 098). A 2019 lease says "tenant" and "landlord"; a 2022 lease
says "renter" and "rental provider". Both must be read, generated and reported on, so the
vocabulary is data, not scattered string literals.

Nothing here reads a clock: every function takes the date it is asked about.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from types import MappingProxyType
from typing import Final, Literal

from latch.contracts.types import Era

# (start date inclusive, era, the Act version that commenced it).
# date.min opens the first interval; the Act itself commenced in 1997, but every date
# before 2021-03-29 shares one vocabulary, so one open-ended interval is enough.
# None = no single Act version introduced that era (it is the baseline).
ERA_STARTS: Final[tuple[tuple[date, Era, int | None], ...]] = (
    (date.min, Era.PRE_2021, None),
    (date(2021, 3, 29), Era.FROM_2021, 98),
    (date(2025, 11, 25), Era.FROM_2025, 111),
)

# modern term -> legacy terms (lower-case). The FIRST legacy term is the canonical one:
# it is what to_era() writes when rewriting into Era.PRE_2021.
# CONFIRM WITH LEGAL REVIEW.
MODERN_TO_LEGACY: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        "renter": ("tenant",),
        "rental provider": ("landlord",),
        "residential rental agreement": ("tenancy agreement", "residential tenancy agreement"),
        "rented premises": ("rented premises",),
    }
)

# legacy term -> modern term. Derived, so the two directions can never disagree.
LEGACY_TO_MODERN: Final[Mapping[str, str]] = MappingProxyType(
    {legacy: modern for modern, legacies in MODERN_TO_LEGACY.items() for legacy in legacies}
)

TermKey = Literal["renter", "rental_provider", "agreement"]

# The modern term each report-facing key names.
_TERM_KEYS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "renter": "renter",
        "rental_provider": "rental provider",
        "agreement": "residential rental agreement",
    }
)

# Every term in either vocabulary, longest first, so "residential rental agreement" is
# matched before "rental provider" can claim its "rental".
_ALL_TERMS: Final[tuple[str, ...]] = tuple(
    sorted({*MODERN_TO_LEGACY, *LEGACY_TO_MODERN}, key=len, reverse=True)
)

# One alternation, word-bounded, with an optional plural "s" captured separately so the
# replacement can carry it over ("renters" -> "tenants").
_TERM_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(" + "|".join(re.escape(t) for t in _ALL_TERMS) + r")(s?)\b",
    re.IGNORECASE,
)


def era_for(d: date) -> Era:
    """The vocabulary era in force on `d` (inclusive of each era's first day)."""
    era = ERA_STARTS[0][1]
    for start, candidate, _version in ERA_STARTS:
        if d >= start:
            era = candidate
        else:
            break
    return era


def version_for_era(era: Era) -> int | None:
    """The Act version that commenced `era`, or None for the pre-2021 baseline."""
    for _start, candidate, version in ERA_STARTS:
        if candidate is era:
            return version
    raise ValueError(f"unknown era: {era!r}")


def expand_terms(text: str) -> set[str]:
    """Every vocabulary variant of the terms appearing in `text`, lower-case, singular.

    For query expansion: searching "renter" should also find "tenant". A term's own
    spelling is always included, and plurals are folded to the singular form.
    """
    found: set[str] = set()
    for match in _TERM_RE.finditer(text):
        term_text = match.group(1).lower()
        modern = LEGACY_TO_MODERN.get(term_text, term_text)
        found.add(modern)
        found.update(MODERN_TO_LEGACY[modern])
        found.add(term_text)
    return found


def to_era(text: str, era: Era) -> str:
    """Rewrite the party vocabulary in `text` into `era`, preserving case and plurals.

    'Landlord' -> 'Rental provider', 'TENANTS' -> 'RENTERS', 'tenancy agreement' ->
    'residential rental agreement'. Matching is longest-term-first on word boundaries, so
    no term is rewritten twice and no word is cut in half. Used by corpus (generation) and
    classifier (augmentation).
    """
    legacy = era is Era.PRE_2021

    def replace(match: re.Match[str]) -> str:
        source, plural = match.group(1), match.group(2)
        modern = LEGACY_TO_MODERN.get(source.lower(), source.lower())
        target = MODERN_TO_LEGACY[modern][0] if legacy else modern
        return _match_case(source, target) + _match_case(source, plural)

    return _TERM_RE.sub(replace, text)


def term(key: TermKey, era: Era) -> str:
    """The display word for `key` in `era`: term('renter', Era.PRE_2021) == 'tenant'."""
    modern = _TERM_KEYS[key]
    return MODERN_TO_LEGACY[modern][0] if era is Era.PRE_2021 else modern


def _match_case(source: str, target: str) -> str:
    """Give `target` the capitalisation style of `source`.

    all-upper -> all-upper; every word capitalised -> every word capitalised;
    first letter capitalised -> first letter only ('Landlord' -> 'Rental provider');
    anything else -> unchanged (the vocabulary tables are already lower-case).
    """
    if not target or not source:
        return target
    words = source.split()
    if source.isupper() and any(c.isalpha() for c in source):
        return target.upper()
    if len(words) > 1 and all(w[:1].isupper() for w in words):
        return " ".join(w[:1].upper() + w[1:] for w in target.split())
    if source[:1].isupper():
        return target[:1].upper() + target[1:]
    return target


__all__ = [
    "ERA_STARTS",
    "LEGACY_TO_MODERN",
    "MODERN_TO_LEGACY",
    "TermKey",
    "era_for",
    "expand_terms",
    "term",
    "to_era",
    "version_for_era",
]
