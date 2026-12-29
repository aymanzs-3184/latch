"""V9 — change coherence: a value may only change where the text it is quoted from changed.

§4: "a value change needs a text change in its quoted section at that boundary; a text change
with the same values is recorded as 'no value change'. Catches a model 'changing' a value on
unchanged text, or missing a real change."

For each rule version after the first, and each value:

- the value **changed** from the previous version → the quoted provision's text must differ
  between the day before the boundary and the boundary day (or the provision must not have
  existed the day before — a regulation that commenced that day). Otherwise `failed`.
- the value **did not change** → `passed`, "no value change" (the versions were split for
  another reason, e.g. a structural change).

Inside one version (discovery intervals merged because their values were equal), every
boundary where the quoted provision's text changed is noted as "text changed, no value
change". That is the second half of the plan's sentence: such a boundary is either a wording
change or a missed value change, and the report shows which provisions to look at.

The first version has no predecessor to differ from, so its values are `not_applicable` unless
an internal boundary is noted.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from typing import TYPE_CHECKING

from rulegen.corpus import Corpus
from rulegen.schema import ParamValue
from rulegen.verify import CheckResult

if TYPE_CHECKING:
    from rulegen.compile import RuleVersion

NAME = "a value changes only where its quoted text changes"


def _text_on(corpus: Corpus, act_id: str, section_id: str, on: date) -> str | None:
    section = corpus.section_on(act_id, section_id, on)
    return None if section is None else section.text_sha


def _changed_at(corpus: Corpus, param: ParamValue, boundary: date) -> bool:
    """Did the provision this value is quoted from change on `boundary`?"""
    if param.quote is None:
        return False
    q = param.quote
    return _text_on(corpus, q.act_id, q.section_id, boundary - timedelta(days=1)) != _text_on(
        corpus, q.act_id, q.section_id, boundary
    )


def check(versions: Sequence[RuleVersion], corpus: Corpus) -> dict[int, list[CheckResult]]:
    """{version number: V9 results} for one rule's versions, in order."""
    out: dict[int, list[CheckResult]] = {}
    previous: RuleVersion | None = None
    for version in versions:
        results: list[CheckResult] = []
        internal = [i.start for i in version.intervals[1:]]
        for param in version.extraction.params:
            notes = [d.isoformat() for d in internal if _changed_at(corpus, param, d)]
            note = f"; text changed with no value change at {', '.join(notes)}" if notes else ""
            if previous is None:
                results.append(
                    CheckResult("V9", NAME, "not_applicable", f"first version{note}", param.name)
                )
                continue
            before = previous.extraction.param(param.name)
            old = before.value if before else None
            if old == param.value:
                results.append(
                    CheckResult("V9", NAME, "passed", f"no value change ({old}){note}", param.name)
                )
            elif _changed_at(corpus, param, version.effective_from):
                q = param.quote
                label = f"{q.act_id} s{q.section_id}" if q else "?"
                results.append(
                    CheckResult(
                        "V9",
                        NAME,
                        "passed",
                        f"{old} -> {param.value}: {label} changed on "
                        f"{version.effective_from}{note}",
                        param.name,
                    )
                )
            else:
                results.append(
                    CheckResult(
                        "V9",
                        NAME,
                        "failed",
                        f"{old} -> {param.value} at {version.effective_from}, but the quoted "
                        "provision's text did not change that day",
                        param.name,
                    )
                )
        out[version.version] = results
        previous = version
    return out


__all__ = ["NAME", "check"]
