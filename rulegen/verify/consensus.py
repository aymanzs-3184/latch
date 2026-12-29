"""V4 self-consistency and V5 cross-model agreement — the independence checks.

§4:
- V4 "self-consistency: 3/3 route-A samples agree" — catches an unstable reading.
- V5 "cross-model: route A == route B for every value" — catches one model's misreading.

These two are the only checks that test whether the *reading* is reliable rather than whether
it is grounded. V2 and V3 would both pass on a confident misreading of a genuinely quoted
passage; V4 and V5 are what make that unlikely.

Both are honest about not being able to run:

**V4** needs more than one sample. Under the session route (`record_session.py`) there is one
reading, and one reading cannot disagree with itself, so V4 records `inconclusive`. It is
deliberately not `passed`: a check that cannot fail must not be allowed to satisfy a gate.
Supplying an API credential and re-running with `--mode api` produces three real samples and V4
starts to carry weight.

**V5** needs route B — a different model family, a differently worded prompt
(`extract_b.py`). An interval with no route B reading (no key, no cassette) records
`inconclusive` with the reason, so the report says *why* a value is still pending rather than
merely that it is.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation

from rulegen.schema import RouteResult, RuleExtraction
from rulegen.verify import CheckResult

# Fewer than this many samples cannot disagree, so V4 has nothing to measure.
MIN_SAMPLES_FOR_V4 = 2

V4_NAME = "route A samples agree with each other"
V5_NAME = "route A agrees with route B (a different model family)"


def check_self_consistency(result: RouteResult) -> list[CheckResult]:
    """V4: did every sample read every value the same way?"""
    n = len(result.samples)
    if n < MIN_SAMPLES_FOR_V4:
        return [
            CheckResult(
                "V4",
                V4_NAME,
                "inconclusive",
                (
                    f"only {n} sample from {result.model}; a single reading cannot disagree "
                    "with itself. Re-run with an API credential (--mode api) for three."
                ),
                param.name,
            )
            for param in (result.consensus.params if result.consensus else [])
        ] or [CheckResult("V4", V4_NAME, "inconclusive", f"only {n} sample from {result.model}")]

    out: list[CheckResult] = []
    for name, agreed in sorted(result.agreement.items()):
        if agreed == n:
            out.append(CheckResult("V4", V4_NAME, "passed", f"{agreed}/{n} agree", name))
        else:
            readings = sorted(
                {str(p.value) for p in (s.param(name) for s in result.samples) if p is not None}
            )
            out.append(
                CheckResult(
                    "V4",
                    V4_NAME,
                    "failed",
                    f"only {agreed}/{n} agree; samples read {readings}",
                    name,
                )
            )
    return out


def check_cross_model(
    route_a: RuleExtraction,
    route_b: RuleExtraction | None,
    *,
    route_b_model: str | None = None,
    missing_reason: str = "no route B reading for this interval",
) -> list[CheckResult]:
    """V5: equality (as decimals) between the two routes' values, one result per value."""
    if route_b is None:
        return [
            CheckResult(
                "V5",
                V5_NAME,
                "inconclusive",
                (
                    f"{missing_reason}. Route B (extract_b.py) needs OPENROUTER_API_KEY, "
                    "GEMINI_API_KEY or OPENAI_API_KEY, or a recorded cassette; agreement between "
                    "two prompts to "
                    "the same model family would not be independent evidence, so nothing is "
                    "claimed here."
                ),
                param.name,
            )
            for param in route_a.params
        ]

    out: list[CheckResult] = []
    b_values: Mapping[str, str | None] = route_b.values
    for param in route_a.params:
        theirs = b_values.get(param.name, "<absent>")
        if theirs == param.value or _same_number(theirs, param.value):
            # Both values are plain decimals (ParamValue), so "1" and "1.00" are one reading of
            # "one month" written two ways, not a disagreement (gemma3, 2019-04-03, P5.1).
            written = f"; route B wrote {theirs}" if theirs != param.value else ""
            out.append(
                CheckResult(
                    "V5",
                    V5_NAME,
                    "passed",
                    f"both routes read {param.value}"
                    + (f" ({route_b_model})" if route_b_model else "")
                    + written,
                    param.name,
                )
            )
        elif theirs is None:
            # Not a disagreement about the number: route B found no value it could ground.
            # Still `failed` (V5 is equality, and nothing has confirmed route A's reading), but
            # the reviewer is told why, in route B's own words.
            why = [n.strip() for n in route_b.notes.split(";") if n.strip().startswith(param.name)]
            out.append(
                CheckResult(
                    "V5",
                    V5_NAME,
                    "failed",
                    f"route A read {param.value!r}; route B returned no grounded value"
                    + (f" ({'; '.join(why)})" if why else ""),
                    param.name,
                )
            )
        else:
            out.append(
                CheckResult(
                    "V5",
                    V5_NAME,
                    "failed",
                    f"route A read {param.value!r}, route B read {theirs!r}",
                    param.name,
                )
            )
    return out


def _same_number(a: str | None, b: str | None) -> bool:
    """Equal as decimals; False when either is missing or not a number."""
    if a is None or b is None:
        return False
    try:
        return Decimal(a) == Decimal(b)
    except InvalidOperation:
        return False


__all__ = [
    "MIN_SAMPLES_FOR_V4",
    "V4_NAME",
    "V5_NAME",
    "check_cross_model",
    "check_self_consistency",
]
