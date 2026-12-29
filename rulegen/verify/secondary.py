"""V6 — cross-source: the current interval's value == what official guidance says.

§4: "current interval == route C (CAV / RTBA / Justice Connect). Catches misread law, or a stale
corpus (e.g. missed v115). On failure: PENDING + report."

Guidance describes the law as it is *now*, so V6 speaks only to the version still in force;
for a historical version it is `not_applicable` (the one check where that outcome satisfies the
gate — see `verify.SATISFIED_BY_NOT_APPLICABLE`). For the current version:

- every guidance reading that states the value agrees with route A → `passed`;
- any guidance reading disagrees → `failed`, naming the source and the day it was snapshotted;
- no guidance reading states it (no URL, no snapshot, no model) → `inconclusive`, with why.
"""

from __future__ import annotations

from collections.abc import Sequence

from rulegen.schema import RuleExtraction
from rulegen.secondary import SecondaryReading
from rulegen.verify import CheckResult

NAME = "the current value agrees with official guidance"


def check(
    route_a: RuleExtraction, readings: Sequence[SecondaryReading], *, current: bool
) -> list[CheckResult]:
    out: list[CheckResult] = []
    for param in route_a.params:
        if not current:
            out.append(
                CheckResult(
                    "V6",
                    NAME,
                    "not_applicable",
                    "historical version; guidance describes only the law now",
                    param.name,
                )
            )
            continue
        stated: list[tuple[str, str, str]] = []  # (source, day, value)
        for r in readings:
            if r.reading is None:
                continue
            theirs = r.reading.extraction.param(param.name)
            if theirs is not None and theirs.value is not None:
                stated.append((r.source_id, r.snapshot_day or "?", theirs.value))
        if not stated:
            gaps = "; ".join(f"{r.source_id}: {r.reason}" for r in readings) or "no source named"
            out.append(CheckResult("V6", NAME, "inconclusive", gaps, param.name))
            continue
        disagree = [s for s in stated if s[2] != param.value]
        if disagree:
            src, day, value = disagree[0]
            out.append(
                CheckResult(
                    "V6",
                    NAME,
                    "failed",
                    f"route A read {param.value}; {src} (snapshot {day}) says {value}",
                    param.name,
                )
            )
        else:
            sources = ", ".join(f"{s} ({d})" for s, d, _v in stated)
            out.append(
                CheckResult(
                    "V6", NAME, "passed", f"{param.value} agrees with {sources}", param.name
                )
            )
    return out


__all__ = ["NAME", "check"]
