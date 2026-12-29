"""Stage 6 — turn intervals plus extractions into `latch/rules/pack/*.yaml` and its evidence.

Spec: `docs/plans/rule_authoring.md` §3 stage 6. Three things happen here, in this order,
and the order matters:

1. **Merge.** `merge_equal_params` collapses consecutive intervals whose *values* are the same.
   Discovery deliberately over-splits — a change to any target section opens a new interval,
   even a section that holds no value — so without this the pack would carry nine versions of
   the rent-increase rule where the law has two. The merged interval keeps the **earliest**
   boundary, because that is where the value actually started to apply.

2. **Status.** Each value's `status` comes from the value-level checks (V2, V3, V4, V5):
   `machine_verified` only when every one of them passed, `PENDING_LEGAL_REVIEW` otherwise. The
   rule's `enabled` needs more than that — see `decide_enabled`.

3. **Write.** The evidence JSON first, then its sha256, then the YAML that points at it. That
   order is forced: bundle A's loader refuses an enabled rule whose `evidence_sha256` does not
   match the file on disk, so the evidence has to exist before the rule can name it.

No date here comes from anywhere but `versions.json` (or a date the law states, recorded with
its passage in `targets.yaml`), and no value from anywhere but an extraction that passed
grounding. The only numbers this module invents are version numbers.

A **parameter-less** rule (`targets.yaml` `params: {}`) has no value to read: the provision
itself is the rule (RTA s 539: during the COVID-19 suspension a notice of a rent increase must
not be given at all). No route reads it; `no_reading` stands in for route A with an empty,
honest "nothing to read", the versions come straight from discovery and the rule's in-force
window, and the gate is the interval-level checks (`CheckSet.rule_verified`).
"""

from __future__ import annotations

import dataclasses
import hashlib
import itertools
import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import jinja2

from latch.rules.constants import PENDING_LEGAL_REVIEW
from rulegen import resolutions
from rulegen.certify import Certification
from rulegen.corpus import Corpus
from rulegen.discover import RuleTargetSpec
from rulegen.extract_a import build_id, company
from rulegen.intervals import Boundary, Interval, rta_version_on
from rulegen.resolutions import Displacement, InForce, Resolutions
from rulegen.schema import RouteResult, RuleExtraction
from rulegen.secondary import SecondaryReading
from rulegen.verify import (
    CheckResult,
    CheckSet,
    coherence,
    consensus,
    dates,
    entailment,
    grounding,
    text_copies,
    values,
)
from rulegen.verify import secondary as cross_source

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = ROOT / "rulegen" / "templates"
PACK_DIR = ROOT / "latch" / "rules" / "pack"
EVIDENCE_DIR = ROOT / "rulegen" / "out" / "evidence"
GOLDEN_DIR = ROOT / "latch" / "rules" / "tests" / "golden" / "generated"

# The engineering slack in the bond comparison: not a legal value, so it carries no status.
# 10.00 absorbs the cent-level disagreement between the ways a monthly rent can be derived
# from a weekly one, so the tool does not flag a bond that is wrong by rounding.
BOND_TOLERANCE = "10.00"
# The month-from-weekly divisor the bond template is pinned to (the CAV 52/12 method).
WEEKS_DIVISOR = 12
# What `RouteResult.model` says for a parameter-less rule, which no model reads.
NO_READING_MODEL = "none:parameter-less"
NO_READING_NOTE = (
    "parameter-less rule (targets.yaml params: {}): there is no value to read, so no model read "
    "this text; the version comes from discovery and the rule's recorded in-force window"
)
# The value-level checks that have nothing to say about a rule with no values.
_NO_VALUE_CHECKS: tuple[tuple[str, str], ...] = (
    ("V2", "quote is verbatim"),
    ("V3", "value appears in its quote"),
    ("V4", "self-consistency across samples"),
    ("V5", "a second model family agrees"),
    ("V6", "official guidance agrees"),
    ("V7", "a second copy of the text agrees"),
    ("V9", "a value changes only where its quoted text changes"),
    ("V10", "the quote entails the claim"),
)
# `RuleSpec.act_version` is defined as "the RTA version in force at effective_from", so one
# instrument is privileged by the contract. Named here rather than defaulted deep in a helper,
# and it matches `latch/config/legal.py: LegalSettings.act_id`.
PRINCIPAL_ACT = "rta1997vic"


class CompileError(Exception):
    """The pack cannot be built from these inputs."""


@dataclass(frozen=True, slots=True)
class PackFeedback:
    """Pack-level results fed back into pass 2 (see `rulegen.verify`, "two passes").

    `v12` is keyed by rule id (one verdict per rule); `v14` by (rule id, version), one result
    per mutation of that version.
    """

    v12: Mapping[str, Sequence[CheckResult]]
    v14: Mapping[tuple[str, int], Sequence[CheckResult]]
    # V1 (whole pack) and V11 (per rule), with details that do not change between passes, so
    # recording them in the evidence cannot break V13. Keyed by rule id.
    pack_wide: Mapping[str, Sequence[CheckResult]] = field(default_factory=dict)


# V13 cannot be a verdict *inside* the files it is about: a file cannot attest to its own
# reproducibility. It is checked over the whole pack at the end of every run (report.md, exit
# code); the evidence records that, so every V1-V14 has an entry.
V13_NOTE = CheckResult(
    "V13",
    "re-running gives a byte-identical pack",
    "not_applicable",
    "checked over the whole pack at the end of every run (report.md); a file cannot attest to "
    "its own reproducibility",
)


@dataclass(frozen=True, slots=True)
class RuleVersion:
    """One file in the pack: a merged interval, its extraction, and its check results."""

    rule_id: str
    version: int
    effective_from: date
    effective_to: date | None
    act_version: int
    boundary: Boundary | None
    extraction: RuleExtraction
    checks: CheckSet
    intervals: tuple[Interval, ...]  # the discovery intervals this version absorbed
    route_a: RouteResult
    route_b: RouteResult | None = None  # route B's reading of the representative interval
    route_b_note: str = ""  # why there is no route B reading, when there is none
    route_c: tuple[SecondaryReading, ...] = ()  # guidance readings (current version only)
    certification: Certification | None = None  # a person's sign-off (D19, certify.py)
    resolutions: Resolutions = field(default_factory=Resolutions)  # targets.yaml, D21
    parameterless: bool = False  # targets.yaml `params: {}`: gated by the interval checks

    @property
    def filename(self) -> str:
        return f"{self.rule_id}.v{self.version}.yaml"

    @property
    def evidence_path(self) -> str:
        """Relative to the repo root, which is what `RuleSpec.evidence` means."""
        return f"rulegen/out/evidence/{self.rule_id}.v{self.version}.json"


# ---- 1. merge ---------------------------------------------------------------------------


def merge_equal_params(
    intervals: Sequence[Interval],
    extractions: Mapping[str, RouteResult],
    *,
    split_at: Sequence[date] = (),
) -> list[tuple[Interval, list[Interval]]]:
    """Group consecutive intervals whose extracted values are identical.

    A group also ends where the timeline is not contiguous (a displaced period cut it, see
    `apply_displacements`) and at every recorded split point (`targets.yaml: split_at`), where
    the law's meaning changed although the number this rule reads did not.

    Returns [(representative interval, every interval it covers)], the representative being the
    **first** of each run. The representative's `start` and `boundary` become the rule version's
    `effective_from` and `boundary`; the last member's `end` becomes `effective_to`, which is
    stitched on by the caller.

    An interval with no source, or whose extraction is missing or found the rule inapplicable,
    is dropped — the engine then answers `no_version_in_force`, which is the honest answer for
    a period whose law we cannot read (every version of the Act before 2011-01-01 is PDF-only).
    """
    usable: list[tuple[Interval, RuleExtraction]] = []
    for interval in intervals:
        if interval.no_source:
            continue
        result = extractions.get(interval.interval_id)
        if result is None or result.consensus is None:
            log.warning("%s: no usable extraction; no rule version", interval.interval_id)
            continue
        if not result.consensus.rule_applies:
            log.info("%s: route A says the rule does not apply here", interval.interval_id)
            continue
        usable.append((interval, result.consensus))

    splits = set(split_at)
    out: list[tuple[Interval, list[Interval]]] = []
    for _key, group in itertools.groupby(usable, key=lambda pair: _value_key(pair[1])):
        members: list[Interval] = []
        for interval, _ in group:
            breaks = members and (members[-1].end != interval.start or interval.start in splits)
            if breaks:
                out.append((members[0], members))
                members = []
            members.append(interval)
        out.append((members[0], members))
    return out


def apply_displacements(
    intervals: Sequence[Interval], displaced: Sequence[Displacement], corpus: Corpus
) -> list[Interval]:
    """Cut every displaced period out of the rule's timeline.

    An interval overlapping [start, end) keeps only its parts outside it. The part after the
    window starts on the window's end, which must be a commencement date (so it has a boundary
    instrument, like every other version start); the part before ends on the window's start,
    which may be a date the law states (`grounding`). Both parts keep the interval's id, and so
    its extraction: the text that applied either side of the window is the same text.
    """
    out = list(intervals)
    for window in displaced:
        clipped: list[Interval] = []
        for interval in out:
            end = interval.end or date.max
            if end <= window.start or interval.start >= window.end:
                clipped.append(interval)
                continue
            if interval.start < window.start:
                clipped.append(dataclasses.replace(interval, end=window.start))
            if interval.end is None or interval.end > window.end:
                clipped.append(
                    dataclasses.replace(
                        interval,
                        start=window.end,
                        boundary=_boundary_on(corpus, window.end),
                        dates=tuple(d for d in interval.dates if d >= window.end),
                    )
                )
        out = clipped
    return sorted(out, key=lambda i: i.start)


def apply_in_force(
    intervals: Sequence[Interval], window: InForce, corpus: Corpus
) -> list[Interval]:
    """Clip a rule's timeline to its in-force window [start, end).

    Intervals outside the window are dropped and overlapping ones are clipped to it. The first
    interval with a source then starts on the window's first day: the law states the provision
    operated from then (s 535: "taken always to have had effect on and after 29 March 2020")
    although its text only appears in a later version, and any source-less interval in between
    is absorbed. That start must be grounded like any displaced bound (`grounding_problems`).
    """
    inside: list[Interval] = []
    for interval in sorted(intervals, key=lambda i: i.start):
        end = interval.end or date.max
        if end <= window.start or interval.start >= window.end:
            continue
        start = max(interval.start, window.start)
        clipped_end = window.end if interval.end is None else min(interval.end, window.end)
        boundary = interval.boundary if start == interval.start else _boundary_on(corpus, start)
        inside.append(
            dataclasses.replace(
                interval,
                start=start,
                end=clipped_end,
                boundary=boundary,
                dates=tuple(d for d in interval.dates if start <= d < clipped_end),
            )
        )
    first_live = next((k for k, i in enumerate(inside) if not i.no_source), None)
    if first_live is None:
        return []
    head = inside[first_live]
    if head.start > window.start:
        head = dataclasses.replace(
            head, start=window.start, boundary=_boundary_on(corpus, window.start)
        )
    return [head, *inside[first_live + 1 :]]


def no_reading(spec: RuleTargetSpec, intervals: Sequence[Interval]) -> dict[str, RouteResult]:
    """Route A's place for a parameter-less rule: every interval with a source "read" as having
    nothing to read. Not a model's output, and the evidence says so (`NO_READING_MODEL`)."""
    out: dict[str, RouteResult] = {}
    for interval in intervals:
        if interval.no_source:
            continue
        extraction = RuleExtraction(
            rule_id=spec.rule_id,
            interval_id=interval.interval_id,
            params=[],
            rule_applies=True,
            structural_change=False,
            notes=NO_READING_NOTE,
        )
        out[interval.interval_id] = RouteResult(
            route="a",
            rule_id=spec.rule_id,
            interval_id=interval.interval_id,
            model=NO_READING_MODEL,
            prompt_version="none",
            samples=[],
            consensus=extraction,
            agreement={},
        )
    return out


def _boundary_on(corpus: Corpus, on: date) -> Boundary | None:
    """The instrument version commencing on `on`, preferring the principal Act."""
    commencing = corpus.versions_commencing_on(on)
    if not commencing:
        return None
    act_id = PRINCIPAL_ACT if PRINCIPAL_ACT in commencing else sorted(commencing)[0]
    label = commencing[act_id]
    return Boundary(act_id=act_id, version_no=_numeric(label), version_label=label)


def _value_key(extraction: RuleExtraction) -> tuple[Any, ...]:
    """What makes two intervals "the same rule version".

    The values, and also `structural_change`: a period where the text grew an exception the
    template cannot express is a different rule version even when the numbers match, because it
    has a different `enabled`.
    """
    return (
        tuple(sorted(extraction.values.items())),
        extraction.structural_change,
    )


# ---- 2. status --------------------------------------------------------------------------


def run_value_checks(
    spec: RuleTargetSpec,
    interval: Interval,
    route_a: RouteResult,
    corpus: Corpus,
    *,
    route_b: RouteResult | None = None,
    route_b_note: str = "no route B reading for this interval",
    route_c: Sequence[SecondaryReading] = (),
    current: bool = False,
    judge: entailment.Judge | None = None,
    austlii_root: Path = text_copies.AUSTLII_DIR,
    act_id: str = PRINCIPAL_ACT,
    grounded: Mapping[date, str] | None = None,
) -> CheckSet:
    """The value-level checks for one interval: V2-V7 and V10, plus V8 for its dates.

    `grounded`: displaced-period bounds the law states in words (see `resolutions`), which V8
    accepts alongside commencement dates.

    V9 needs the neighbouring versions and V12/V14 a compiled pack, so they are added by
    `build_versions` and by pass 2.
    """
    checks = CheckSet()
    extraction = route_a.consensus
    if extraction is None:
        checks.add(
            CheckResult(
                "V4",
                consensus.V4_NAME,
                "failed",
                f"the samples could not agree: {route_a.agreement}",
            )
        )
        return checks
    if route_b is not None and company(route_b.model) == company(route_a.model):
        # Checked per interval too, because a multi-model replay can pair readers differently
        # in different intervals: one company reading twice is not a second opinion (V5).
        route_b_note = (
            f"route B ({route_b.model}) is the same company as route A ({route_a.model}); "
            "not an independent reading"
        )
        route_b = None
    checks.extend(grounding.check(extraction, corpus))
    checks.extend(values.check(extraction))
    checks.extend(consensus.check_self_consistency(route_a))
    checks.extend(
        consensus.check_cross_model(
            extraction,
            route_b.consensus if route_b else None,
            route_b_model=route_b.model if route_b else None,
            missing_reason=route_b_note,
        )
    )
    checks.extend(cross_source.check(extraction, route_c, current=current))
    checks.extend(text_copies.check(extraction, corpus, root=austlii_root))
    checks.extend(dates.check_interval(interval, corpus, grounded=grounded))
    checks.extend(
        entailment.check(
            extraction,
            judge or entailment.CassetteJudge(None),
            corpus=corpus,
            on=interval.start,
            act_id=act_id,
        )
    )
    return checks


def run_rule_checks(
    interval: Interval, corpus: Corpus, *, grounded: Mapping[date, str] | None = None
) -> CheckSet:
    """The interval-level checks for a parameter-less rule: V8 on its dates, and an explicit
    `not_applicable` for every value check (there is no value, quote or reading to check)."""
    checks = CheckSet()
    for check, name in _NO_VALUE_CHECKS:
        checks.add(CheckResult(check, name, "not_applicable", "parameter-less rule: no value"))
    checks.extend(dates.check_interval(interval, corpus, grounded=grounded))
    return checks


def status_for(checks: CheckSet, param: str) -> str:
    """`machine_verified` or the pending sentinel — §4's status assignment, per value."""
    return "machine_verified" if checks.verified(param) else PENDING_LEGAL_REVIEW


def rule_status(version: RuleVersion) -> str:
    """A parameter-less rule's status (its citation's): what its interval-level checks say."""
    return "machine_verified" if version.checks.rule_verified() else PENDING_LEGAL_REVIEW


def value_status(version: RuleVersion, param: str) -> str:
    """`certified` when a person signed this value off (D19), else what the checks say."""
    if version.certification is not None and param in version.certification.values:
        return "certified"
    return status_for(version.checks, param)


def decide_enabled(version: RuleVersion) -> tuple[bool, list[str]]:
    """Whether this rule version may be switched on, and every reason it may not.

    §4: `enabled: true` needs every check passed for every value, **no**
    `unexpected_candidates` and **no** `structural_change`. The reasons are returned rather
    than just the verdict, because they are the most useful thing in the generated report: a
    rule that is off and does not say why is a rule nobody will ever turn on.
    """
    blockers = _blockers(version)
    if version.certification is None:
        reasons = [reason for reason, _waivable in blockers]
    else:
        # D19: a person's sign-off waives what reading can settle, never a failed check.
        reasons = [reason for reason, waivable in blockers if not waivable]
    return (not reasons), reasons


def waived(version: RuleVersion) -> list[str]:
    """The blockers a sign-off set aside, recorded in the evidence so nobody has to guess."""
    if version.certification is None:
        return []
    return [reason for reason, waivable in _blockers(version) if waivable]


def _blockers(version: RuleVersion) -> list[tuple[str, bool]]:
    """Every reason the rule may not be enabled, each with whether a sign-off may waive it."""
    out: list[tuple[str, bool]] = []
    if version.parameterless:
        blocking = version.checks.rule_blocking()
        if blocking:
            waivable = all(b.endswith(":inconclusive") for b in blocking)
            out.append((f"rule: {', '.join(blocking)}", waivable))
    for param in version.extraction.params:
        if param.value is None:
            out.append((f"{param.name}: no value stated in the source text", False))
            continue
        blocking = version.checks.blocking(param.name)
        if blocking:
            # Inconclusive means "could not check", which a reader can settle. Failed (or a
            # required check that never ran) means a check found a problem: never waived.
            waivable = all(b.endswith(":inconclusive") for b in blocking)
            out.append((f"{param.name}: {', '.join(blocking)}", waivable))
    if version.extraction.structural_change:
        # Resolved only when every flagged quote has a recorded resolution (resolutions.py).
        # A flag with no quotes at all cannot be matched to anything, so it stays a blocker.
        quotes = version.extraction.structural_quotes
        uncovered = version.resolutions.uncovered(quotes)
        if uncovered or not quotes:
            example = f", e.g. {uncovered[0].label}" if uncovered else ""
            reason = (
                "structural_change: the text carries a condition the template's shape cannot "
                f"express{example}"
            )
            out.append((reason, True))
    candidates = sorted({c for i in version.intervals for c in i.unexpected_candidates})
    if candidates:
        reason = (
            f"unexpected_candidates: {len(candidates)} provision(s) look like they belong to "
            f"this rule but are not in its source set, e.g. {candidates[0]}"
        )
        out.append((reason, True))
    out.extend(
        (f"{r.check} failed: {r.detail}", False) for r in version.checks.pack_level_failures()
    )
    return out


# ---- 3. write ---------------------------------------------------------------------------


def build_versions(
    spec: RuleTargetSpec,
    intervals: Sequence[Interval],
    extractions: Mapping[str, RouteResult],
    corpus: Corpus,
    *,
    act_id: str = PRINCIPAL_ACT,
    route_b: Mapping[str, RouteResult | str] | None = None,
    route_c: Sequence[SecondaryReading] = (),
    judge: entailment.Judge | None = None,
    feedback: PackFeedback | None = None,
    austlii_root: Path = text_copies.AUSTLII_DIR,
) -> list[RuleVersion]:
    """Merge, check and number the rule versions for one rule.

    `route_b` maps interval id -> route B's result, or a sentence saying why there is none.
    `feedback` carries pass 1's V12/V14 results; without it they are "not run", so no value of
    this rule can be verified (which is right: nothing has checked the compiled rule yet).
    """
    res = spec.resolutions
    problems = resolutions.grounding_problems(res.windows, corpus, set(corpus.commencement_dates()))
    if problems:
        raise CompileError(f"{spec.rule_id}: dated window not grounded: {problems}")
    grounded = resolutions.grounded_dates(res.windows)
    if spec.parameterless:
        extractions = no_reading(spec, intervals)
    timeline = apply_displacements(intervals, res.displaced, corpus)
    if res.in_force is not None:
        timeline = apply_in_force(timeline, res.in_force, corpus)
    starts = {i.start for i in intervals}
    stray = [d for d in res.split_at if d not in starts]
    if stray:
        raise CompileError(
            f"{spec.rule_id}: split_at {stray} is not the start of a discovery interval"
        )
    merged = merge_equal_params(timeline, extractions, split_at=res.split_at)
    out: list[RuleVersion] = []
    readings_b = route_b or {}
    for number, (representative, members) in enumerate(merged, start=1):
        route_a = extractions[representative.interval_id]
        extraction = route_a.consensus
        if extraction is None:  # pragma: no cover — merge_equal_params filtered these out
            continue
        b = readings_b.get(representative.interval_id, "route B was not run")
        b_result = b if isinstance(b, RouteResult) else None
        b_note = b if isinstance(b, str) else ""
        current = members[-1].end is None
        c = tuple(route_c) if current else ()
        if spec.parameterless:
            span = dataclasses.replace(representative, end=members[-1].end)
            checks = run_rule_checks(span, corpus, grounded=grounded)
            b_note = "parameter-less rule: nothing for route B to read"
        else:
            checks = run_value_checks(
                spec,
                representative,
                route_a,
                corpus,
                route_b=b_result,
                route_b_note=b_note or "no route B reading for this interval",
                route_c=c,
                current=current,
                judge=judge,
                austlii_root=austlii_root,
                act_id=act_id,
                grounded=grounded,
            )
        out.append(
            RuleVersion(
                rule_id=spec.rule_id,
                version=number,
                effective_from=representative.start,
                effective_to=members[-1].end,
                act_version=rta_version_on(corpus, representative.start, act_id),
                boundary=representative.boundary,
                extraction=extraction,
                checks=checks,
                intervals=tuple(members),
                route_a=route_a,
                route_b=b_result,
                route_b_note=b_note,
                route_c=c,
                resolutions=res,
                parameterless=spec.parameterless,
            )
        )
    for version_no, results in coherence.check(out, corpus).items():
        out[version_no - 1].checks.extend(results)
    if feedback is not None:
        for version in out:
            version.checks.extend(feedback.pack_wide.get(spec.rule_id, ()))
            version.checks.extend(feedback.v12.get(spec.rule_id, ()))
            version.checks.extend(feedback.v14.get((spec.rule_id, version.version), ()))
            version.checks.add(V13_NOTE)
    return out


def evidence_json(version: RuleVersion, *, enabled: bool, reasons: Sequence[str]) -> str:
    """The evidence file: every quote, every sample, every check result, and the verdict.

    This is the audit trail the rule file points at, and the only place the *whole* story is
    written down. `rules.md` loader check 7 hashes it, so it is deliberately boring and stable:
    sorted keys, LF, no timestamps that change between runs.
    """
    payload: dict[str, Any] = {
        "rule_id": version.rule_id,
        "version": version.version,
        "effective_from": version.effective_from.isoformat(),
        "effective_to": version.effective_to.isoformat() if version.effective_to else None,
        "act_version": version.act_version,
        "boundary": version.boundary.to_json() if version.boundary else None,
        "generated_by": build_id({"extract": version.route_a.model}),
        "route_a": {
            "model": version.route_a.model,
            "prompt_version": version.route_a.prompt_version,
            "samples": [s.model_dump(mode="json") for s in version.route_a.samples],
            "agreement": version.route_a.agreement,
        },
        "route_b": (
            {
                "model": version.route_b.model,
                "prompt_version": version.route_b.prompt_version,
                "reading": version.route_b.samples[0].model_dump(mode="json"),
            }
            if version.route_b is not None
            else {"missing": version.route_b_note or "no route B reading"}
        ),
        "route_c": [
            {
                "source": r.source_id,
                "snapshot": r.snapshot_day,
                "values": r.reading.extraction.values if r.reading else None,
                "missing": r.reason or None,
            }
            for r in version.route_c
        ],
        "values": {
            param.name: {
                "value": param.value,
                "unit": param.unit,
                "status": value_status(version, param.name),
                "quote": param.quote.model_dump(mode="json") if param.quote else None,
                "defined_by_reference": param.defined_by_reference,
                "checks": [r.to_json() for r in version.checks.for_param(param.name)],
            }
            for param in version.extraction.params
        },
        "structural_change": version.extraction.structural_change,
        "structural_quotes": [
            q.model_dump(mode="json") for q in version.extraction.structural_quotes
        ],
        "notes": version.extraction.notes,
        "checks": version.checks.to_json(),
        "check_grid": version.checks.grid(),
        "intervals_covered": [i.to_json() for i in version.intervals],
        "enabled": enabled,
        "enabled_blocked_by": list(reasons),
        "certification": (
            {**version.certification.to_json(), "waived": waived(version)}
            if version.certification is not None
            else None
        ),
        "resolutions": _resolutions_json(version),
    }
    if version.parameterless:
        # Only for a rule with no values, so every other evidence file keeps its bytes.
        payload["parameterless"] = True
        payload["rule_status"] = rule_status(version)
    return json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def _resolutions_json(version: RuleVersion) -> dict[str, Any] | None:
    """The recorded legal resolutions that bear on this version (D21), or None if there are
    none. Who resolved them is stated, so an AI analysis never passes for a person's review."""
    res = version.resolutions
    if res.empty:
        return None
    start, end = version.effective_from, version.effective_to
    out: dict[str, Any] = {
        "resolved_by": res.resolved_by,
        "structural": res.matched(version.extraction.structural_quotes),
        # The windows adjoining this version: the reason it starts or ends where it does.
        "displaced_periods": [
            d.to_json() for d in res.displaced if d.end == start or d.start == end
        ],
        "split_at": [d.isoformat() for d in res.split_at if d in (start, end)],
        "neighbours_acknowledged": dict(sorted((res.acknowledged or {}).items())),
    }
    if res.in_force is not None:  # only when set, so other evidence files keep their bytes
        out["in_force"] = res.in_force.to_json()
    return out


def render(
    version: RuleVersion, *, enabled: bool, evidence_sha: str, env: jinja2.Environment
) -> str:
    """One rule file. Every value in the context is either a date from `versions.json`, a
    checked extraction, or template-pinned engineering."""
    template = env.get_template(f"{version.rule_id}.yaml.j2")
    primary = version.extraction.params[0].quote if version.extraction.params else None
    citation_section = citation_for(version.rule_id)
    constants = {
        param.name: {
            "value": param.value,
            "status": value_status(version, param.name),
            "source": (
                {
                    "act_id": param.quote.act_id,
                    "section_id": param.quote.section_id,
                    "version_no": _numeric(param.quote.version_label),
                }
                if param.quote
                else None
            ),
        }
        for param in version.extraction.params
        if param.value is not None
    }
    boundary_note = (
        f"{version.boundary.act_id} v{version.boundary.version_label} commenced "
        f"{version.effective_from}"
        if version.boundary
        else "no instrument commenced on this date"
    )
    body = template.render(
        id=version.rule_id,
        version=version.version,
        effective_from=version.effective_from.isoformat(),
        effective_to=version.effective_to.isoformat() if version.effective_to else None,
        act_version=version.act_version,
        boundary=version.boundary,
        boundary_note=boundary_note,
        constants=constants,
        citation={
            "act_id": citation_section[0],
            "section_id": citation_section[1],
            "status": rule_status(version) if version.parameterless else _weakest(constants),
        },
        tolerance=BOND_TOLERANCE if version.rule_id == "vic.bond.maximum" else "0.00",
        weeks_divisor=WEEKS_DIVISOR,
        generated_by=build_id({"extract": version.route_a.model}),
        evidence=version.evidence_path,
        evidence_sha256=evidence_sha,
        enabled=enabled,
        # Pre-rendered YAML scalars: json.dumps of a str is a valid YAML double-quoted string.
        certified_by=(
            json.dumps(version.certification.certified_by) if version.certification else "null"
        ),
        certified_on=(
            version.certification.certified_on.isoformat() if version.certification else "null"
        ),
        shape_note=(
            (
                "Parameter-less (no value to read) and checked: "
                if version.parameterless
                else f"Values read from {primary.label if primary else 'the sources'} and checked: "
            )
            + ", ".join(f"{k}={v}" for k, v in sorted(version.checks.grid().items()))
        ),
        resolved_by=version.resolutions.resolved_by,
        resolution_lines=_resolution_lines(version),
    )
    # One trailing newline, LF, no trailing blank lines: the pack sha is over these bytes.
    return body.rstrip("\n") + "\n"


def _resolution_lines(version: RuleVersion) -> list[str]:
    """One comment line per recorded resolution touching this version (the evidence has the
    principle and reason for each)."""
    data = _resolutions_json(version)
    if data is None:
        return []
    lines = [f"structural: {s['quote']} -> {s['treatment']}" for s in data["structural"]]
    lines += [
        f"displaced: no version in force {d['from']}..{d['to']} ({d['by']} governs)"
        for d in data["displaced_periods"]
    ]
    lines += [f"split at {d} (meaning changed, value did not)" for d in data["split_at"]]
    if "in_force" in data:
        window = data["in_force"]
        lines.append(f"in force only {window['from']}..{window['to']} (grounded, see evidence)")
    return lines


def citation_for(rule_id: str) -> tuple[str, str]:
    """The provision the report quotes: the rule's first seed, as it stands in this version.

    Not the provision a value happened to come from — a renter reading "your bond may be too
    high" should be shown s 31, not the regulation that sets the threshold.
    """
    seeds = {
        "vic.bond.maximum": (PRINCIPAL_ACT, "31"),
        "vic.rent_increase.notice_period": (PRINCIPAL_ACT, "44"),
        "vic.rent_increase.frequency": (PRINCIPAL_ACT, "44"),
        "vic.bond.lodgement": (PRINCIPAL_ACT, "406"),
        "vic.rent_increase.covid_suspension": (PRINCIPAL_ACT, "539"),
        "vic.bond.not_lodged": (PRINCIPAL_ACT, "406"),
        "vic.rent.advance": (PRINCIPAL_ACT, "40"),
        "vic.rent_increase.term_frequency": (PRINCIPAL_ACT, "44"),
        "vic.rent_increase.term_notice": (PRINCIPAL_ACT, "44"),
    }
    if rule_id not in seeds:
        raise CompileError(f"no citation provision recorded for {rule_id}")
    return seeds[rule_id]


def _weakest(constants: Mapping[str, Mapping[str, Any]]) -> str:
    """The citation is only as checked as the weakest value it stands behind."""
    statuses = {c["status"] for c in constants.values()}
    if PENDING_LEGAL_REVIEW in statuses or not statuses:
        return PENDING_LEGAL_REVIEW
    return "certified" if statuses == {"certified"} else "machine_verified"


def _numeric(version_label: str) -> int:
    """ "098" -> 98, "079A" -> 79. The frozen contract types a version as `int`."""
    digits = "".join(c for c in version_label if c.isdigit())
    return int(digits) if digits else 0


def environment(template_dir: Path = TEMPLATE_DIR) -> jinja2.Environment:
    """Jinja with whitespace control on, so the rendered YAML is stable and tidy."""
    return jinja2.Environment(
        loader=jinja2.FileSystemLoader(template_dir),
        undefined=jinja2.StrictUndefined,  # a missing context key is a build failure
        trim_blocks=True,
        lstrip_blocks=False,
        keep_trailing_newline=True,
        # The output is YAML, not HTML. Autoescaping would turn the apostrophe in
        # "one month's rent" into &#39; inside compute_note and corrupt every rule
        # file. The only thing interpolated is values the generator produced and
        # checked, never anything a user supplied.
        autoescape=False,  # noqa: S701 - YAML output; see above
    )


def write_version(
    version: RuleVersion,
    *,
    pack_dir: Path = PACK_DIR,
    evidence_dir: Path = EVIDENCE_DIR,
    env: jinja2.Environment | None = None,
) -> tuple[Path, Path, bool, list[str]]:
    """Write one rule's evidence and YAML. Returns (yaml path, evidence path, enabled, reasons)."""
    env = env or environment()
    enabled, reasons = decide_enabled(version)

    evidence_dir.mkdir(parents=True, exist_ok=True)
    evidence_body = evidence_json(version, enabled=enabled, reasons=reasons)
    evidence_path = evidence_dir / f"{version.rule_id}.v{version.version}.json"
    evidence_path.write_text(evidence_body, encoding="utf-8", newline="\n")
    evidence_sha = hashlib.sha256(evidence_body.encode("utf-8").replace(b"\r\n", b"\n")).hexdigest()

    pack_dir.mkdir(parents=True, exist_ok=True)
    yaml_path = pack_dir / version.filename
    yaml_path.write_text(
        render(version, enabled=enabled, evidence_sha=evidence_sha, env=env),
        encoding="utf-8",
        newline="\n",
    )
    return yaml_path, evidence_path, enabled, reasons


def stamp() -> str:
    """A date, not a timestamp: a pack regenerated twice in one day must not differ (V13)."""
    return datetime.now(tz=UTC).date().isoformat()


__all__ = [
    "BOND_TOLERANCE",
    "EVIDENCE_DIR",
    "GOLDEN_DIR",
    "PACK_DIR",
    "PRINCIPAL_ACT",
    "WEEKS_DIVISOR",
    "CompileError",
    "PackFeedback",
    "RuleVersion",
    "apply_in_force",
    "build_versions",
    "citation_for",
    "decide_enabled",
    "environment",
    "evidence_json",
    "merge_equal_params",
    "no_reading",
    "render",
    "rule_status",
    "run_rule_checks",
    "run_value_checks",
    "status_for",
    "value_status",
    "waived",
    "write_version",
]
