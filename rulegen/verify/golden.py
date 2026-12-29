"""V12 — generated boundary cases, run against the real engine. Build-level.

§4: "generated golden tests (±1 day around every boundary, ±1 unit around every threshold) run
against the real engine; catches engine/template disagreement with the extracted values."

The cases are **generated from the pack**, so a new rule version is covered the moment it
exists and nobody has to remember to write tests for it. They go to
`latch/rules/tests/golden/generated/`, which `rules.md` assigns to rulegen, and they are run by
bundle A's own `test_engine_golden.py` as well as from here.

What each case asserts is the narrow thing the plan asks for: that the engine, loading this
pack, agrees with the value that was extracted — on the day a version starts, the day before it
starts, the day before it ends, the day it ends, and either side of each numeric threshold. A
disagreement means the template and the extraction say different things, which no amount of
grounding would catch.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import holidays
import yaml

from latch.contracts import (
    BondLodgement,
    Fact,
    FieldName,
    Mode,
    Outcome,
    RentPeriod,
    RuleId,
    RuleResult,
    Timeline,
    canonical_duration,
    parse_fact,
)
from latch.rules.engine import Engine
from latch.rules.loader import CompiledRule, RulePack
from rulegen.verify import CheckResult

# Monday is 0, so a weekday index at or above this is a weekend.
SATURDAY = 5

NAME = "generated boundary cases agree with the engine"

# Timeline fields a case may need that the frozen contract does not have yet. `bond_lodged_date`
# is the date on the renter's RTBA receipt; adding it is contract change I-001, and bundle A's
# own test_engine_golden.py skips such cases for the same reason. A case that needs one is
# reported INCONCLUSIVE: the case is right, the contract is not there, and calling that a
# failure would blame the wrong thing.
PENDING_TIMELINE_FIELDS = ("bond_lodged_date",)


def _unavailable(case: Case) -> list[str]:
    """Timeline fields this case needs that the contract does not define."""
    return sorted(set(case.timeline) - set(Timeline.model_fields))


_DOC = UUID("00000000-0000-0000-0000-000000000001")

# The anchor each rule's version is selected by, and the facts a case needs.
ANCHORS = {
    "vic.bond.maximum": "agreement_date",
    "vic.rent_increase.notice_period": "notice_date",
    "vic.rent_increase.frequency": "notice_date",
    "vic.bond.lodgement": "bond_paid_date",
    "vic.rent_increase.covid_suspension": "notice_date",
    "vic.bond.not_lodged": "agreement_date",
    "vic.rent.advance": "agreement_date",
    "vic.rent_increase.term_frequency": "assessment_date",
    "vic.rent_increase.term_notice": "assessment_date",
}


@dataclass(frozen=True, slots=True)
class Case:
    """One generated golden case, in the shape `test_engine_golden.py` parametrises over."""

    name: str
    facts: dict[str, str]
    timeline: dict[str, str]
    expect: dict[str, Any]
    mode: Mode = "evaluation"

    def to_yaml_obj(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "mode": self.mode}
        if self.facts:
            out["facts"] = dict(self.facts)
        out["timeline"] = dict(self.timeline)
        out["expect"] = self.expect
        return out


def generate(pack: RulePack, rule_id: str) -> list[Case]:
    """Every boundary case for one rule, in a stable order."""
    versions = pack.rules.get(RuleId(rule_id))
    if not versions:
        return []
    cases: list[Case] = []
    for compiled in versions:
        cases.extend(_date_cases(rule_id, compiled, versions))
        cases.extend(_threshold_cases(rule_id, compiled))
    return cases


def _date_cases(
    rule_id: str, compiled: CompiledRule, versions: tuple[CompiledRule, ...]
) -> list[Case]:
    """±1 day at each end of the version's interval."""
    spec = compiled.spec
    out: list[Case] = []
    covered = {v.spec.effective_from for v in versions}

    probes: list[tuple[str, date, bool]] = [
        (f"v{spec.version}_first_day", spec.effective_from, True),
        (f"v{spec.version}_day_before", spec.effective_from - timedelta(days=1), False),
    ]
    if spec.effective_to is not None:
        probes += [
            (f"v{spec.version}_last_day", spec.effective_to - timedelta(days=1), True),
            (f"v{spec.version}_effective_to", spec.effective_to, False),
        ]

    for name, anchor, inside in probes:
        # "Outside this version" only means not_assessed if no OTHER version covers the day.
        other = _version_on(versions, anchor)
        if inside:
            expect: dict[str, Any] = {"rule_version": spec.version}
        elif other is not None:
            expect = {"rule_version": other.spec.version}
        else:
            expect = {"outcome": "not_assessed", "reason_code": "no_version_in_force"}
        if anchor in covered and not inside:
            # The day a neighbouring version starts: assert the neighbour, not an outcome.
            pass
        out.append(_case(rule_id, compiled, name, anchor, expect))
    return out


def _threshold_cases(rule_id: str, compiled: CompiledRule) -> list[Case]:
    """Either side of each numeric constant, where the rule has an amount to vary."""
    if rule_id == "vic.rent.advance":
        return _advance_cases(rule_id, compiled)
    if rule_id in TERM_CASES:
        return TERM_CASES[rule_id](rule_id, compiled)
    if rule_id != "vic.bond.maximum":
        # The date rules' threshold is the constant itself; ±1 day around it is generated by
        # the notice/frequency cases below.
        return _date_threshold_cases(rule_id, compiled)

    spec = compiled.spec
    threshold = compiled.constants.get("rent_threshold")
    months = compiled.constants.get("cap_months", Decimal(1))
    if threshold is None:
        return []
    anchor = spec.effective_from
    weekly = (threshold - Decimal("1.00")).quantize(Decimal("0.01"))
    cap = (weekly * 52 / 12 * months).quantize(Decimal("0.01"))
    tolerance = compiled.tolerance
    # A version that reads the lease term needs a start date in every case; a start date with no
    # end date is a periodic agreement, so these cases test the ordinary threshold.
    term = (
        {"start_date": anchor.isoformat()}
        if "fixed_term_over_5_years" in spec.inputs.derived
        else {}
    )
    out = [
        _case(
            rule_id,
            compiled,
            f"v{spec.version}_bond_at_cap_plus_tolerance",
            anchor,
            {"outcome": "compliant", "computed": {"cap": f"{cap:.2f}"}},
            facts={
                **term,
                "rent_amount": f"{weekly:.2f}",
                "rent_period": RentPeriod.WEEK.value,
                "bond_amount": f"{cap + tolerance:.2f}",
            },
        ),
        _case(
            rule_id,
            compiled,
            f"v{spec.version}_bond_one_cent_over_tolerance",
            anchor,
            {"outcome": "breach", "reason_code": "breach"},
            facts={
                **term,
                "rent_amount": f"{weekly:.2f}",
                "rent_period": RentPeriod.WEEK.value,
                "bond_amount": f"{cap + tolerance + Decimal('0.01'):.2f}",
            },
        ),
        _case(
            rule_id,
            compiled,
            f"v{spec.version}_rent_at_threshold_still_applies",
            anchor,
            {"outcome": "compliant"},
            facts={
                **term,
                "rent_amount": f"{threshold:.2f}",
                "rent_period": RentPeriod.WEEK.value,
                "bond_amount": f"{(threshold * 52 / 12 * months).quantize(Decimal('0.01')):.2f}",
            },
        ),
        _case(
            rule_id,
            compiled,
            f"v{spec.version}_rent_one_cent_above_threshold_not_applicable",
            anchor,
            {"outcome": "not_applicable", "reason_code": "not_applicable"},
            facts={
                **term,
                "rent_amount": f"{threshold + Decimal('0.01'):.2f}",
                "rent_period": RentPeriod.WEEK.value,
                "bond_amount": "999999.00",
            },
        ),
    ]
    long_threshold = compiled.constants.get("long_lease_threshold")
    if long_threshold is not None:
        out += _long_lease_cases(rule_id, compiled, threshold, long_threshold)
    return out


def _long_lease_cases(
    rule_id: str, compiled: CompiledRule, threshold: Decimal, long_threshold: Decimal
) -> list[Case]:
    """A fixed term of more than 5 years (reg 9, 2019): the cap applies at or below the ordinary
    threshold under either standard form, is undetermined between the two thresholds (the form
    decides and the lease's fields do not say), and does not apply above the long one. A term of
    exactly 5 years keeps the ordinary threshold."""
    spec = compiled.spec
    anchor = spec.effective_from
    six_years = {"start_date": anchor.isoformat(), "end_date": _years_later(anchor, 6).isoformat()}
    five_exactly = {
        "start_date": anchor.isoformat(),
        "end_date": (_years_later(anchor, 5) - timedelta(days=1)).isoformat(),
    }
    cent = Decimal("0.01")
    v = f"v{spec.version}"

    def weekly(rent: Decimal, term: dict[str, str]) -> dict[str, str]:
        return {**term, "rent_amount": f"{rent:.2f}", "rent_period": RentPeriod.WEEK.value,
                "bond_amount": "999999.00"}  # fmt: skip

    undetermined = {"outcome": "insufficient_data", "reason_code": "undetermined"}
    not_applicable = {"outcome": "not_applicable", "reason_code": "not_applicable"}
    return [
        _case(rule_id, compiled, f"{v}_long_lease_rent_at_threshold_applies", anchor,
              {"outcome": "breach", "reason_code": "breach"}, facts=weekly(threshold, six_years)),
        _case(rule_id, compiled, f"{v}_long_lease_rent_one_cent_above_threshold_undetermined",
              anchor, undetermined, facts=weekly(threshold + cent, six_years)),
        _case(rule_id, compiled, f"{v}_long_lease_rent_at_long_threshold_undetermined", anchor,
              undetermined, facts=weekly(long_threshold, six_years)),
        _case(rule_id, compiled, f"{v}_long_lease_rent_above_long_threshold_not_applicable",
              anchor, not_applicable, facts=weekly(long_threshold + cent, six_years)),
        _case(rule_id, compiled, f"{v}_term_of_exactly_5_years_keeps_the_threshold", anchor,
              not_applicable, facts=weekly(threshold + cent, five_exactly)),
    ]  # fmt: skip


def _advance_cases(rule_id: str, compiled: CompiledRule) -> list[Case]:
    """vic.rent.advance: either side of each limit. Rent payable weekly is held to
    weekly_advance_weeks (s 41) at any rent; fortnightly rent (weekly = half, so exact) to
    advance_months, unless the weekly rent is above the threshold (s 40(2)). A lease that states
    no advance rent is not_stated."""
    spec = compiled.spec
    anchor = spec.effective_from
    v = f"v{spec.version}"
    cent = Decimal("0.01")
    threshold = compiled.constants["rent_threshold"]
    weeks = compiled.constants["weekly_advance_weeks"]
    months = compiled.constants["advance_months"]
    long_threshold = compiled.constants.get("long_lease_threshold")
    # A start and no end date: a periodic lease, for the version that reads the term (reg 9).
    term = (
        {"start_date": anchor.isoformat()}
        if "fixed_term_over_5_years" in spec.inputs.derived
        else {}
    )
    weekly = (threshold - Decimal("1.00")).quantize(cent)
    week_max = (weekly * weeks).quantize(cent)
    month_max = (weekly * 52 / 12 * months).quantize(cent)

    def lease(
        period: RentPeriod,
        per_week: Decimal,
        advance: Decimal | None,
        extra: dict[str, str] | None = None,
    ) -> dict[str, str]:
        rent = per_week * 2 if period is RentPeriod.FORTNIGHT else per_week
        out = {
            **(extra if extra is not None else term),
            "rent_amount": f"{rent:.2f}",
            "rent_period": period.value,
        }
        if advance is not None:
            out["advance_rent_amount"] = f"{advance:.2f}"
        return out

    breach = {"outcome": "breach", "reason_code": "breach"}
    not_applicable = {"outcome": "not_applicable", "reason_code": "not_applicable"}
    week, fortnight = RentPeriod.WEEK, RentPeriod.FORTNIGHT
    big = Decimal("999999.00")
    out = [
        _case(rule_id, compiled, f"{v}_weekly_rent_advance_at_limit", anchor,
              {"outcome": "compliant", "computed": {"max_advance": f"{week_max:.2f}"}},
              facts=lease(week, weekly, week_max)),
        _case(rule_id, compiled, f"{v}_weekly_rent_advance_one_cent_over", anchor, breach,
              facts=lease(week, weekly, week_max + cent)),
        # s 41 applies "despite section 40": no rent threshold for rent paid weekly.
        _case(rule_id, compiled, f"{v}_weekly_rent_above_threshold_still_limited", anchor,
              breach, facts=lease(week, threshold + cent, (threshold + cent) * weeks + cent)),
        _case(rule_id, compiled, f"{v}_fortnightly_rent_advance_at_limit", anchor,
              {"outcome": "compliant", "computed": {"max_advance": f"{month_max:.2f}"}},
              facts=lease(fortnight, weekly, month_max)),
        _case(rule_id, compiled, f"{v}_fortnightly_rent_advance_one_cent_over", anchor, breach,
              facts=lease(fortnight, weekly, month_max + cent)),
        _case(rule_id, compiled, f"{v}_rent_at_threshold_still_applies", anchor, breach,
              facts=lease(fortnight, threshold, big)),
        _case(rule_id, compiled, f"{v}_rent_one_cent_above_threshold_not_applicable", anchor,
              not_applicable, facts=lease(fortnight, threshold + cent, big)),
        _case(rule_id, compiled, f"{v}_no_advance_rent_stated", anchor,
              {"outcome": "not_applicable", "reason_code": "not_stated"},
              facts=lease(fortnight, weekly, None)),
    ]  # fmt: skip
    if long_threshold is not None:
        six_years = {
            "start_date": anchor.isoformat(),
            "end_date": _years_later(anchor, 6).isoformat(),
        }
        out += [
            _case(rule_id, compiled, f"{v}_long_lease_rent_above_threshold_undetermined", anchor,
                  {"outcome": "insufficient_data", "reason_code": "undetermined"},
                  facts=lease(fortnight, threshold + cent, big, six_years)),
            _case(rule_id, compiled, f"{v}_long_lease_rent_above_long_threshold_not_applicable",
                  anchor, not_applicable,
                  facts=lease(fortnight, long_threshold + cent, big, six_years)),
        ]  # fmt: skip
    return out


def _term_cases(constant: str, fact: str, unit: str) -> Callable[[str, CompiledRule], list[Case]]:
    """Cases for a rule on a rent increase term: the lease's own figure at the legal minimum is
    compliant, one unit under it breaches, and a lease with no such term is not_stated."""

    def cases(rule_id: str, compiled: CompiledRule) -> list[Case]:
        spec = compiled.spec
        anchor = spec.effective_from
        n = int(compiled.constants[constant])
        v = f"v{spec.version}"
        return [
            _case(rule_id, compiled, f"{v}_term_at_the_minimum", anchor, {"outcome": "compliant"},
                  facts={fact: canonical_duration(f"{n} {unit}")}),
            _case(rule_id, compiled, f"{v}_term_one_{unit}_short", anchor,
                  {"outcome": "breach", "reason_code": "breach"},
                  facts={fact: canonical_duration(f"{n - 1} {unit}")}),
            _case(rule_id, compiled, f"{v}_no_term_stated", anchor,
                  {"outcome": "not_applicable", "reason_code": "not_stated"}),
        ]  # fmt: skip

    return cases


def _not_lodged_cases(rule_id: str, compiled: CompiledRule) -> list[Case]:
    """A term keeping the bond out of the RTBA breaches; one saying it is lodged complies; a
    lease silent on lodgement is not_stated."""
    spec = compiled.spec
    anchor = spec.effective_from
    v = f"v{spec.version}"
    return [
        _case(rule_id, compiled, f"{v}_bond_not_lodged", anchor,
              {"outcome": "breach", "reason_code": "breach"},
              facts={"bond_lodgement": BondLodgement.NOT_LODGED.value}),
        _case(rule_id, compiled, f"{v}_bond_lodged", anchor, {"outcome": "compliant"},
              facts={"bond_lodgement": BondLodgement.LODGED.value}),
        _case(rule_id, compiled, f"{v}_lodgement_not_stated", anchor,
              {"outcome": "not_applicable", "reason_code": "not_stated"}),
    ]  # fmt: skip


# Rules on a lease's own terms (D32), by rule id.
TERM_CASES: dict[str, Callable[[str, CompiledRule], list[Case]]] = {
    "vic.rent_increase.term_frequency": _term_cases(
        "min_months_between", "increase_interval", "month"
    ),
    "vic.rent_increase.term_notice": _term_cases("min_notice_days", "increase_notice", "day"),
    "vic.bond.not_lodged": _not_lodged_cases,
}


def _years_later(start: date, years: int) -> date:
    """Same clamping as `latch.rules.derive`: 29 February -> 28 February."""
    try:
        return start.replace(year=start.year + years)
    except ValueError:
        return start.replace(year=start.year + years, day=28)


def _date_threshold_cases(rule_id: str, compiled: CompiledRule) -> list[Case]:
    """±1 unit around a date-measured constant (notice days, months, business days)."""
    spec = compiled.spec
    anchor = spec.effective_from
    out: list[Case] = []

    if rule_id == "vic.rent_increase.notice_period":
        days = int(compiled.constants["min_notice_days"])
        for label, offset, outcome in (
            ("exactly_min_notice", days, "compliant"),
            ("one_day_short", days - 1, "breach"),
        ):
            out.append(
                _case(
                    rule_id,
                    compiled,
                    f"v{spec.version}_{label}",
                    anchor,
                    # The engine renders every money-like Decimal as f"{d:.2f}", so a day
                    # count comes back as "60.00". Matching that is the point of V12: the
                    # canonical form is part of the contract the report reads.
                    {"outcome": outcome, "computed": {"notice_days": f"{offset:.2f}"}},
                    timeline_extra={"increase_effective_date": anchor + timedelta(days=offset)},
                )
            )
    elif rule_id == "vic.rent_increase.frequency":
        months = int(compiled.constants["min_months_between"])
        start = anchor
        earliest = _add_months(start, months)
        for label, when, outcome in (
            ("exactly_min_months", earliest, "compliant"),
            ("one_day_early", earliest - timedelta(days=1), "breach"),
        ):
            out.append(
                _case(
                    rule_id,
                    compiled,
                    f"v{spec.version}_{label}",
                    anchor,
                    {"outcome": outcome},
                    facts={"start_date": start.isoformat()},
                    timeline_extra={"increase_effective_date": when},
                )
            )
    elif rule_id == "vic.rent_increase.covid_suspension":
        # Parameter-less: giving the notice at all was prohibited (s 539(2)), so a notice on
        # the first and on the last day the version is in force breaches, with nothing else
        # supplied. The day either side is the date cases' "not in force".
        last = (spec.effective_to or anchor + timedelta(days=1)) - timedelta(days=1)
        for label, when in (("notice_on_first_day", anchor), ("notice_on_last_day", last)):
            out.append(
                _case(
                    rule_id,
                    compiled,
                    f"v{spec.version}_{label}_breaches",
                    when,
                    {"outcome": "breach", "reason_code": "breach"},
                )
            )
    elif rule_id == "vic.bond.lodgement":
        days = int(compiled.constants["lodge_within_business_days"])
        lodge_by = _business_days_after(anchor, days)
        for label, when, outcome in (
            ("lodged_on_the_last_business_day", lodge_by, "compliant"),
            ("lodged_one_day_late", lodge_by + timedelta(days=1), "breach"),
        ):
            out.append(
                _case(
                    rule_id,
                    compiled,
                    f"v{spec.version}_{label}",
                    anchor,
                    {"outcome": outcome},
                    timeline_extra={"bond_lodged_date": when},
                )
            )
    return out


def _case(
    rule_id: str,
    compiled: CompiledRule,
    name: str,
    anchor: date,
    expect: dict[str, Any],
    *,
    facts: dict[str, str] | None = None,
    timeline_extra: dict[str, date] | None = None,
) -> Case:
    """Assemble one case with the anchor the rule resolves on."""
    anchor_name = ANCHORS[rule_id]
    # `agreement_date` and `assessment_date` are required by the contract's Timeline whatever
    # the rule resolves on, so every case carries them. Where the rule's own anchor is a
    # different date, agreement_date is set to the same day: a lease signed and noticed on one
    # day is unusual but valid, and it keeps the case minimal — nothing in it exists except
    # what the rule reads.
    timeline: dict[str, str] = {
        "agreement_date": anchor.isoformat(),
        "assessment_date": date(2026, 9, 28).isoformat(),
        anchor_name: anchor.isoformat(),
    }
    for key, value in (timeline_extra or {}).items():
        timeline[key] = value.isoformat()

    all_facts = dict(facts or {})
    # The anchor is a fact as well as a timeline date for the rules whose inputs name it.
    if rule_id == "vic.bond.maximum":
        all_facts.setdefault("agreement_date", anchor.isoformat())
    return Case(name=name, facts=all_facts, timeline=timeline, expect=expect)


def _version_on(versions: tuple[CompiledRule, ...], on: date) -> CompiledRule | None:
    for compiled in versions:
        spec = compiled.spec
        if spec.effective_from <= on and (spec.effective_to is None or on < spec.effective_to):
            return compiled
    return None


def _add_months(start: date, months: int) -> date:
    """Same clamping as `expr._add_months`, so the generated case matches the engine."""
    total = start.month - 1 + months
    year = start.year + total // 12
    month = total % 12 + 1
    day = min(
        start.day,
        [31, 29 if _leap(year) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1],
    )
    return date(year, month, day)


def _leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def _business_days_after(start: date, n: int) -> date:
    """Same as `expr._business_days_after`: VIC public holidays, weekends skipped."""
    # Same construction as `latch.rules.expr`, so a generated case and the engine agree about
    # which days are business days. Library version pinned in pyproject.toml.
    vic = holidays.country_holidays("AU", subdiv="VIC")
    day = start
    remaining = n
    while remaining > 0:
        day += timedelta(days=1)
        if day.weekday() < SATURDAY and day not in vic:
            remaining -= 1
    return day


def write(cases_by_rule: Mapping[str, list[Case]], out_dir: Path) -> list[Path]:
    """`latch/rules/tests/golden/generated/<rule_id>.yaml`, LF, stable order."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for rule_id, cases in sorted(cases_by_rule.items()):
        path = out_dir / f"{rule_id}.yaml"
        header = (
            f"# GENERATED by rulegen -- do not edit. Boundary cases for {rule_id}:\n"
            "# the first and last day of every rule version, the day either side, and one unit\n"
            "# either side of every threshold. Regenerate with `python -m rulegen compile`.\n"
        )
        body = yaml.safe_dump(
            [c.to_yaml_obj() for c in cases], sort_keys=False, allow_unicode=True, width=100
        )
        path.write_text(header + body, encoding="utf-8", newline="\n")
        written.append(path)
    return written


def check(pack: RulePack, cases_by_rule: Mapping[str, list[Case]]) -> list[CheckResult]:
    """V12: run every generated case against the engine built from this pack.

    One result per rule, because a per-case result would bury the verdict in 44 lines of
    `passed`. A rule whose every case needs a Timeline field the contract lacks comes back
    `inconclusive` rather than `failed` — the cases are right, the contract is not there yet.
    """
    engine = Engine(pack)
    out: list[CheckResult] = []
    for rule_id, cases in sorted(cases_by_rule.items()):
        failures: list[str] = []
        skipped: list[str] = []
        ran = 0
        for case in cases:
            missing = _unavailable(case)
            if missing:
                skipped.append(f"{case.name} needs Timeline.{missing[0]}")
                continue
            result = _run(engine, rule_id, case)
            if isinstance(result, str):
                failures.append(result)
                continue
            ran += 1
            failures.extend(_compare(case, result))
        out.append(_verdict(rule_id, failures, skipped, ran))
    return out


def _run(engine: Engine, rule_id: str, case: Case) -> RuleResult | str:
    """The engine's result for one case, or a message describing why it could not run."""
    try:
        facts: dict[str, Fact] = {k: parse_fact(FieldName(k), v) for k, v in case.facts.items()}
        timeline = Timeline.model_validate(case.timeline)
        determination = engine.determine(_DOC, facts, timeline, [], mode=case.mode)
        return next(r for r in determination.results if r.rule_id == rule_id)
    except Exception as e:  # any failure at all is a V12 failure, and is reported as one
        return f"{case.name}: raised {type(e).__name__}: {e}"


def _compare(case: Case, result: RuleResult) -> list[str]:
    """Every way this case's expectation and the engine's answer disagree."""
    problems: list[str] = []
    for key, want in case.expect.items():
        if key == "computed":
            problems += [
                f"{case.name}: computed.{name} is {result.computed.get(name)!r}, expected {value!r}"
                for name, value in want.items()
                if result.computed.get(name) != value
            ]
            continue
        expected = Outcome(want) if key == "outcome" else want
        actual = _actual(result, key)
        if actual != expected:
            problems.append(f"{case.name}: {key} is {actual!r}, expected {expected!r}")
    return problems


def _verdict(rule_id: str, failures: list[str], skipped: list[str], ran: int) -> CheckResult:
    if failures:
        return CheckResult("V12", NAME, "failed", f"{rule_id}: " + "; ".join(failures[:8]))
    if skipped and ran == 0:
        return CheckResult(
            "V12",
            NAME,
            "inconclusive",
            f"{rule_id}: every case needs a Timeline field the contract lacks "
            f"(contract change I-001): {skipped[0]}",
        )
    if skipped:
        return CheckResult(
            "V12",
            NAME,
            "inconclusive",
            f"{rule_id}: {ran} cases agree, {len(skipped)} need a Timeline field the contract "
            f"lacks (contract change I-001): {skipped[0]}",
        )
    return CheckResult("V12", NAME, "passed", f"{rule_id}: {ran} cases agree")


def _actual(result: RuleResult, key: str) -> object:
    """One field of a RuleResult by name, for comparing against a case's expectation."""
    if key == "outcome":
        return result.outcome
    if key == "reason_code":
        return result.reason_code
    if key == "rule_version":
        return result.rule_version
    return getattr(result, key, None)


def read_cases(path: Path) -> list[Case]:
    rows = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    return [
        Case(
            name=r["name"],
            facts=r.get("facts", {}),
            timeline=r["timeline"],
            expect=r["expect"],
            mode=r.get("mode", "evaluation"),
        )
        for r in rows
    ]


def to_json(cases: list[Case]) -> str:
    return json.dumps([c.to_yaml_obj() for c in cases], sort_keys=True)


__all__ = [
    "ANCHORS",
    "NAME",
    "PENDING_TIMELINE_FIELDS",
    "Case",
    "check",
    "generate",
    "read_cases",
    "write",
]
