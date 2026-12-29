"""Recorded legal resolutions — the inputs that settle what a model's reading cannot.

Spec: `docs/plans/rule_authoring.md` §4 (structural change, unexpected candidates) and decision
D21. Three kinds, each an entry in `rulegen/targets.yaml` under the rule it affects, each with
the interpretive principle it relies on and a reason, and each copied into the evidence file of
every rule version it touches, so the reasoning travels with the rule:

- **structural resolutions** — route A flags `structural_change` when a provision carries a
  condition the rule's template does not express ("unless an order is in force under section
  33", "Subsection (1) does not apply to … the landlord's principal place of residence"). Each
  flagged quote is matched to a recorded treatment saying how the rule stands toward it. A
  version's flag counts as resolved only when EVERY one of its structural quotes is matched;
  one unmatched quote and the rule stays off.
- **displaced periods** — a window in which another provision governs the subject instead of
  this rule's source (lex specialis / lex posterior: the COVID-19 suspension of rent increases,
  RTA s 539, displaced s 44 from 29 March 2020 until Part 16 was repealed on 28 March 2021).
  The rule has no version in force inside the window, so the engine answers
  `not_assessed / no_version_in_force` — never a "compliant" the law did not support. Each bound
  is a commencement date or a date the cited provision states verbatim (`Grounding`).
- **split points** — a commencement at which the law's meaning changed although the number this
  rule reads did not (reg 9 of the 2019 Regulations prescribing $760 for 5-year-plus
  standard-form leases). The rule gets a separate version there, with its own evidence.
- **an in-force window** — the only period in which the rule's own provision operates, for a
  temporary provision whose start the law backdates (RTA s 539, in Part 16, which s 535 makes
  "taken always to have had effect on and after 29 March 2020" although it was inserted on
  25 April 2020, and which s 615 repealed on 28 March 2021). The rule's versions are clipped to
  the window and the first one starts on its first day. Each bound is grounded like a displaced
  period's.

Nothing here supplies a value. Values still come only from a reading that passed grounding.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Final, Literal, Protocol

from latch.legal.normalise import normalise
from rulegen.corpus import Corpus
from rulegen.schema import Quote

Treatment = Literal[
    "modelled",  # the template already expresses it (the condition IS the rule's test)
    "separate_obligation",  # a distinct duty in the same provision; another rule, or out of scope
    "exception_outside_lease",  # an exception resting on facts no lease field can show
    "narrower_case_conservative",  # a carve-out the rule does not model; can only under-report
    "displaced",  # governed in that window by another provision (see displaced periods)
]
TREATMENTS: Final[frozenset[str]] = frozenset(Treatment.__args__)  # type: ignore[attr-defined]  # Literal exposes its members here

_MONTHS: Final = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip


class ResolutionError(Exception):
    """A resolution in targets.yaml is malformed, or its grounding is not in the law."""


@dataclass(frozen=True, slots=True)
class StructuralResolution:
    """How a rule stands toward one structural quote."""

    act_id: str
    section_id: str
    contains: str  # matched against the quote, both normalised; must be verbatim law text
    treatment: Treatment
    principle: str
    reason: str

    def covers(self, quote: Quote) -> bool:
        return (
            quote.act_id == self.act_id
            and quote.section_id == self.section_id
            and _flat(self.contains) in _flat(quote.text)
        )

    def to_json(self) -> dict[str, str]:
        return {
            "act_id": self.act_id,
            "section_id": self.section_id,
            "contains": self.contains,
            "treatment": self.treatment,
            "principle": self.principle,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class Grounding:
    """A verbatim passage of one instrument version that states a date."""

    act_id: str
    section_id: str
    version_label: str
    text: str

    def to_json(self) -> dict[str, str]:
        return {
            "act_id": self.act_id,
            "section_id": self.section_id,
            "version_label": self.version_label,
            "text": self.text,
        }


@dataclass(frozen=True, slots=True)
class Displacement:
    """[start, end) in which `by` governs instead of the rule's own source."""

    start: date
    end: date  # EXCLUSIVE, like every effective_to
    by: tuple[str, str]  # (act_id, section_id)
    groundings: tuple[Grounding, ...]
    principle: str
    reason: str

    def to_json(self) -> dict[str, Any]:
        return {
            "from": self.start.isoformat(),
            "to": self.end.isoformat(),
            "by": f"{self.by[0]} s{self.by[1]}",
            "grounding": [g.to_json() for g in self.groundings],
            "principle": self.principle,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class InForce:
    """[start, end): the only period in which the rule's own provision operates."""

    start: date
    end: date  # EXCLUSIVE, like every effective_to
    groundings: tuple[Grounding, ...]
    principle: str
    reason: str

    def to_json(self) -> dict[str, Any]:
        return {
            "from": self.start.isoformat(),
            "to": self.end.isoformat(),
            "grounding": [g.to_json() for g in self.groundings],
            "principle": self.principle,
            "reason": self.reason,
        }


class Window(Protocol):
    """A displaced period or an in-force window: dated bounds and the passages stating them."""

    @property
    def start(self) -> date: ...
    @property
    def end(self) -> date: ...
    @property
    def groundings(self) -> tuple[Grounding, ...]: ...


@dataclass(frozen=True, slots=True)
class Resolutions:
    """Everything targets.yaml records for one rule beyond its source map."""

    structural: tuple[StructuralResolution, ...] = ()
    displaced: tuple[Displacement, ...] = ()
    split_at: tuple[date, ...] = ()
    acknowledged: Mapping[str, str] | None = None  # "act/section" -> why it is a neighbour
    resolved_by: str = ""
    in_force: InForce | None = None

    @property
    def windows(self) -> tuple[Window, ...]:
        """Every dated window whose bounds need grounding: displaced periods and the in-force
        window."""
        return (*self.displaced, *((self.in_force,) if self.in_force else ()))

    def uncovered(self, quotes: Iterable[Quote]) -> list[Quote]:
        """The structural quotes no recorded resolution covers (empty = flag resolved)."""
        return [q for q in quotes if not any(r.covers(q) for r in self.structural)]

    def matched(self, quotes: Iterable[Quote]) -> list[dict[str, str]]:
        """One entry per distinct covered quote: which resolution covered it, for the evidence."""
        out: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for q in quotes:
            for r in self.structural:
                if not r.covers(q):
                    continue
                key = (q.label, r.contains)
                if key not in seen:
                    seen.add(key)
                    out.append({"quote": q.label, **r.to_json()})
                break
        return out

    @property
    def empty(self) -> bool:
        return not (
            self.structural or self.displaced or self.split_at or self.acknowledged or self.in_force
        )


def parse(entry: Mapping[str, Any], resolved_by: str) -> Resolutions:
    """The resolution keys of one rule's targets.yaml entry."""
    structural = tuple(
        StructuralResolution(
            act_id=str(r["act_id"]),
            section_id=str(r["section_id"]),
            contains=str(r["contains"]),
            treatment=_treatment(r["treatment"]),
            principle=str(r["principle"]),
            reason=str(r["reason"]),
        )
        for r in entry.get("structural_resolutions", ())
    )
    displaced = tuple(
        Displacement(
            start=_date(d["from"]),
            end=_date(d["to"]),
            by=(str(d["by"]["act_id"]), str(d["by"]["section_id"])),
            groundings=_groundings(d.get("grounding", ())),
            principle=str(d["principle"]),
            reason=str(d["reason"]),
        )
        for d in entry.get("displaced_periods", ())
    )
    for d in displaced:
        if d.end <= d.start:
            raise ResolutionError(f"displaced period {d.start}..{d.end} is empty or reversed")
    in_force = _in_force(entry.get("in_force"))
    acknowledged = entry.get("acknowledged") or {}
    if not isinstance(acknowledged, Mapping):
        raise ResolutionError("acknowledged must map 'act_id/section_id' to a reason")
    return Resolutions(
        structural=structural,
        displaced=displaced,
        split_at=tuple(sorted(_date(s) for s in entry.get("split_at", ()))),
        acknowledged={str(k): str(v) for k, v in acknowledged.items()},
        resolved_by=resolved_by,
        in_force=in_force,
    )


def _in_force(raw: object) -> InForce | None:
    """targets.yaml `in_force: {from, to, grounding, principle, reason}`, or None."""
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ResolutionError("in_force must be a mapping with from, to and grounding")
    window = InForce(
        start=_date(raw["from"]),
        end=_date(raw["to"]),
        groundings=_groundings(raw.get("grounding", ())),
        principle=str(raw["principle"]),
        reason=str(raw["reason"]),
    )
    if window.end <= window.start:
        raise ResolutionError(f"in_force {window.start}..{window.end} is empty or reversed")
    return window


def _groundings(rows: Iterable[Mapping[str, Any]]) -> tuple[Grounding, ...]:
    return tuple(
        Grounding(
            act_id=str(g["act_id"]),
            section_id=str(g["section_id"]),
            version_label=str(g["version_label"]),
            text=str(g["text"]),
        )
        for g in rows
    )


def date_in_words(d: date) -> str:
    """2020-03-29 -> "29 March 2020", the way Victorian legislation prints a date."""
    return f"{d.day} {_MONTHS[d.month - 1]} {d.year}"


def grounded_dates(displacements: Iterable[Window]) -> dict[date, str]:
    """{bound: where the law states it} for every bound a grounding passage states in words.
    Takes displaced periods and in-force windows alike (`Resolutions.windows`).

    Does NOT consult the corpus: `grounding_problems` checks the passages are real law. Used
    where only committed files are available (the pack-only verify, the architecture test).
    """
    out: dict[date, str] = {}
    for d in displacements:
        for bound in (d.start, d.end):
            for g in d.groundings:
                if date_in_words(bound) in _flat(g.text):
                    out[bound] = (
                        f"stated in {g.act_id} s{g.section_id} v{g.version_label}: "
                        f"{date_in_words(bound)!r}"
                    )
    return out


def grounding_problems(
    displacements: Sequence[Window], corpus: Corpus, commencements: set[date]
) -> list[str]:
    """Why a displaced period or in-force window is not grounded: a passage that is not
    verbatim in its version, or a bound that is neither a commencement date nor stated by one
    of its passages."""
    problems: list[str] = []
    for d in displacements:
        for g in d.groundings:
            section = corpus.sections(g.act_id, g.version_label).get(g.section_id)
            if section is None:
                problems.append(f"{g.act_id} s{g.section_id} v{g.version_label} not in the corpus")
            elif _flat(g.text) not in _flat(section.text):
                problems.append(
                    f"grounding text is not verbatim in {g.act_id} s{g.section_id} "
                    f"v{g.version_label}: {g.text[:60]!r}"
                )
        stated = grounded_dates([d])
        for bound in (d.start, d.end):
            if bound not in commencements and bound not in stated:
                problems.append(
                    f"bound {bound} is neither a commencement date nor stated in its "
                    "grounding passages"
                )
    return problems


def _flat(text: str) -> str:
    return " ".join(normalise(text).split())


def _date(value: object) -> date:
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _treatment(value: object) -> Treatment:
    text = str(value)
    if text not in TREATMENTS:
        raise ResolutionError(f"unknown treatment {text!r}; one of {sorted(TREATMENTS)}")
    return text  # type: ignore[return-value]  # checked against the Literal's members just above


__all__ = [
    "TREATMENTS",
    "Displacement",
    "Grounding",
    "InForce",
    "ResolutionError",
    "Resolutions",
    "StructuralResolution",
    "Treatment",
    "Window",
    "date_in_words",
    "grounded_dates",
    "grounding_problems",
    "parse",
]
