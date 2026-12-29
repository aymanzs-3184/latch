"""The verification stack — `docs/plans/rule_authoring.md` §4.

Every check is code, every check writes its result into the evidence file, and every check can
be re-run offline from the cassettes. The point of the stack is not that it makes the values
right; it is that a wrong value has to survive all of it, and §4 is explicit about what it
still cannot prove (interpretive choices like the 52/12 method, which the templates pin and
`compute_note` records).

## Two kinds of check, two consequences

§4's table gives each check a consequence, and they fall into two groups:

- **value-level** (V2, V3, V4, V5, V6, V9, V10) — a failure demotes that one value to
  `PENDING_LEGAL_REVIEW`, which switches the rule off but still compiles it. The rule is then
  evaluated in evaluation mode and listed in `docs/LEGAL_REVIEW.md`.
- **pack-level** (V1, V7, V8, V11, V12, V13, V14) — a failure **fails the build**. These are
  checks about dates, structure, formal properties and reproducibility: if one of them is
  wrong, the pack is not a slightly-doubtful pack, it is a broken one.

Because V12 and V14 need a compiled pack but also decide whether a value is verified, the
generator compiles twice (`pipeline.run_all`): pass 1 compiles with the value-level checks
only (V12/V14 "not run", so nothing can be enabled), the pack-level checks run against it, and
pass 2 recompiles with each rule's V12 and each version's V14 results folded in. The pack-level
checks then run once more on the final pack, and V13 re-renders it to prove it is stable.

## `inconclusive` is not `passed`

A check that could not run — no second model yet for V5, one sample for V4 under the session
route — records `inconclusive`, never `passed`. `machine_verified` requires `passed`, so an
absent check keeps the rule off. That is the whole reason the status ladder is worth having.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

# passed          the check ran and the value survived it
# failed          the check ran and the value did not survive it
# inconclusive    the check could not run (no second route, one sample, no network)
# not_applicable  the check has nothing to say here (no constants to ground, say)
Outcome = Literal["passed", "failed", "inconclusive", "not_applicable"]

# Checks whose failure fails the build rather than demoting one value (§4: "build fails").
PACK_LEVEL: frozenset[str] = frozenset({"V1", "V7", "V8", "V11", "V12", "V13", "V14"})

# What a value must have passed to be machine_verified — §4: "V1-V14 pass for every value in
# the interval". V1, V11 and V13 are about the whole pack: if one fails the build fails and the
# pipeline exits non-zero, so they never reach a rule file. Every other check is recorded per
# value (or per interval, which bears on every value in it) and is listed here. V15 gates the
# PR separately (the evaluation harness), as §4 says.
REQUIRED_FOR_VERIFIED: tuple[str, ...] = (
    "V2",
    "V3",
    "V4",
    "V5",
    "V6",
    "V7",
    "V8",
    "V9",
    "V10",
    "V12",
    "V14",
)

# The two checks for which "nothing to say" is a legitimate answer that satisfies the gate:
# V6 on a historical version (guidance describes only the law now), and V9 on a rule's first
# version (no earlier value to differ from). Everywhere else not_applicable does not satisfy.
SATISFIED_BY_NOT_APPLICABLE: frozenset[str] = frozenset({"V6", "V9"})

# A parameter-less rule (targets.yaml `params: {}`, e.g. the COVID-19 rent-increase suspension)
# has no value for a model to read, so the value checks have nothing to say about it: no quote
# to ground (V2, V3, V7), no samples or second reading to compare (V4, V5), no claim to entail
# (V10), no value to change (V9). For such a rule they are `not_applicable` and satisfy the
# gate; what it must still pass is about its dates and its compiled shape: V8, V12 and V14
# (plus V1, V11 and V13 over the whole pack).
SATISFIED_BY_NOT_APPLICABLE_WITHOUT_VALUES: frozenset[str] = SATISFIED_BY_NOT_APPLICABLE | {
    "V2",
    "V3",
    "V4",
    "V5",
    "V7",
    "V10",
}


@dataclass(frozen=True, slots=True)
class CheckResult:
    """One check's verdict, about one value or about a whole interval."""

    check: str  # "V2"
    name: str  # "quote is verbatim"
    outcome: Outcome
    detail: str = ""
    param: str | None = None  # None = the verdict is about the interval, not one value

    @property
    def ok(self) -> bool:
        return self.outcome == "passed"

    def to_json(self) -> dict[str, Any]:
        return {
            "check": self.check,
            "name": self.name,
            "outcome": self.outcome,
            "detail": self.detail,
            "param": self.param,
        }


@dataclass
class CheckSet:
    """Every result for one rule over one interval."""

    results: list[CheckResult] = field(default_factory=list)

    def add(self, *results: CheckResult) -> None:
        self.results.extend(results)

    def extend(self, results: Iterable[CheckResult]) -> None:
        self.results.extend(results)

    def for_param(self, param: str | None) -> list[CheckResult]:
        """Results about this value, plus the interval-wide ones that also bear on it."""
        return [r for r in self.results if r.param in (param, None)]

    def failures(self) -> list[CheckResult]:
        return [r for r in self.results if r.outcome == "failed"]

    def pack_level_failures(self) -> list[CheckResult]:
        return [r for r in self.failures() if r.check in PACK_LEVEL]

    def _outcomes(self, param: str | None) -> dict[str, str]:
        """{check: worst outcome} over this value's results — one failed mutation (V14) or one
        failed interval date (V8) is enough to make the whole check not pass. `param=None`
        gives the interval-wide results only (a parameter-less rule has nothing else)."""
        order = {"failed": 0, "inconclusive": 1, "not_applicable": 2, "passed": 3}
        out: dict[str, str] = {}
        for r in self.for_param(param):
            if r.check not in out or order[r.outcome] < order[out[r.check]]:
                out[r.check] = r.outcome
        return out

    @staticmethod
    def _satisfied(check: str, outcome: str | None, *, without_values: bool = False) -> bool:
        allowed = (
            SATISFIED_BY_NOT_APPLICABLE_WITHOUT_VALUES
            if without_values
            else SATISFIED_BY_NOT_APPLICABLE
        )
        return outcome == "passed" or (outcome == "not_applicable" and check in allowed)

    def verified(self, param: str) -> bool:
        """True when every required check passed for this value.

        Absence is not success: a required check with no result at all is treated as not
        passed, so forgetting to run one cannot quietly enable a rule.
        """
        outcomes = self._outcomes(param)
        return all(self._satisfied(c, outcomes.get(c)) for c in REQUIRED_FOR_VERIFIED)

    def blocking(self, param: str) -> list[str]:
        """Why this value is not verified — the checks that did not pass, in order."""
        outcomes = self._outcomes(param)
        return [
            f"{check}:{outcomes.get(check, 'not run')}"
            for check in REQUIRED_FOR_VERIFIED
            if not self._satisfied(check, outcomes.get(check))
        ]

    def rule_verified(self) -> bool:
        """`verified` for a parameter-less rule: every required check passed over the interval
        (or, for a value check, had nothing to say). Absence is still not success."""
        outcomes = self._outcomes(None)
        return all(
            self._satisfied(c, outcomes.get(c), without_values=True) for c in REQUIRED_FOR_VERIFIED
        )

    def rule_blocking(self) -> list[str]:
        """`blocking` for a parameter-less rule."""
        outcomes = self._outcomes(None)
        return [
            f"{check}:{outcomes.get(check, 'not run')}"
            for check in REQUIRED_FOR_VERIFIED
            if not self._satisfied(check, outcomes.get(check), without_values=True)
        ]

    def grid(self) -> dict[str, str]:
        """{check: outcome} for the report's check grid; a failure beats a pass."""
        order = {"failed": 0, "inconclusive": 1, "not_applicable": 2, "passed": 3}
        out: dict[str, str] = {}
        for result in self.results:
            current = out.get(result.check)
            if current is None or order[result.outcome] < order[current]:
                out[result.check] = result.outcome
        return out

    def to_json(self) -> list[dict[str, Any]]:
        return [r.to_json() for r in self.results]


def summarise(results: Sequence[CheckResult]) -> str:
    """ "V2 passed, V3 passed, V4 inconclusive" — for a log line."""
    return ", ".join(f"{r.check} {r.outcome}" for r in results)


__all__ = [
    "PACK_LEVEL",
    "REQUIRED_FOR_VERIFIED",
    "SATISFIED_BY_NOT_APPLICABLE",
    "SATISFIED_BY_NOT_APPLICABLE_WITHOUT_VALUES",
    "CheckResult",
    "CheckSet",
    "Outcome",
    "summarise",
]
