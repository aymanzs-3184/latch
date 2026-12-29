"""V1 schema/loader and V11 formal properties of the compiled pack. Both build-level.

§4:
- V1 "`RuleSpec`, `load_pack(env="prod")`, `yamllint`" — catches malformed YAML, bad
  expressions, overlapping versions. Build fails.
- V11 "per rule, intervals don't overlap and are sorted; breach is monotonic in the amount;
  missing input never breaches". Build fails.

V1 is bundle A's loader, used as-is and not reimplemented: if `load_pack` accepts the pack then
the pack is loadable, by definition. That is the point of running the real loader rather than a
copy of its rules.

V11's monotonicity property is the one that catches a sign error or an inverted comparison in a
template — the kind of bug that leaves every value correct and every date correct and still
tells a renter their legal bond is illegal.
"""

from __future__ import annotations

import itertools
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from latch.contracts import (
    Fact,
    FieldName,
    Outcome,
    RentPeriod,
    RuleId,
    Timeline,
    parse_fact,
)
from latch.rules.engine import Engine
from latch.rules.loader import PackError, RulePack, load_pack
from rulegen.verify import CheckResult

V1_NAME = "the pack parses, validates and loads in prod"
V11_NAME = "formal properties of the compiled pack"

_DOC = UUID("00000000-0000-0000-0000-0000000000v1".replace("v", "0"))


def check_loads(
    pack_dir: Path, *, evidence_root: Path
) -> tuple[list[CheckResult], RulePack | None]:
    """V1. Returns the loaded pack so V11 and V12 do not have to load it again."""
    try:
        pack = load_pack(pack_dir, env="prod", require_certified=False, evidence_root=evidence_root)
    except PackError as e:
        return [CheckResult("V1", V1_NAME, "failed", str(e))], None
    rules = sum(len(v) for v in pack.rules.values())
    return (
        [
            CheckResult(
                "V1",
                V1_NAME,
                "passed",
                f"{len(pack.rules)} rules, {rules} versions, pack sha {pack.sha[:12]}",
            )
        ],
        pack,
    )


def check_properties(pack: RulePack) -> list[CheckResult]:
    """V11, on the real pack: interval hygiene, then monotonicity and missing-input safety."""
    out: list[CheckResult] = []
    out.extend(_intervals(pack))
    out.extend(_monotonic(pack))
    out.extend(_missing_input(pack))
    return out


def _intervals(pack: RulePack) -> list[CheckResult]:
    """Versions are sorted, numbered 1..n, and never overlap.

    The loader already enforces this, so a failure here means the loader and this check
    disagree — worth knowing either way.
    """
    out: list[CheckResult] = []
    for rule_id, versions in sorted(pack.rules.items()):
        specs = [v.spec for v in versions]
        problems: list[str] = []
        if [s.version for s in specs] != sorted(s.version for s in specs):
            problems.append("versions are not in date order")
        if sorted(s.version for s in specs) != list(range(1, len(specs) + 1)):
            problems.append(f"versions are not 1..{len(specs)}")
        for prev, nxt in itertools.pairwise(specs):
            if prev.effective_to is None or prev.effective_to > nxt.effective_from:
                problems.append(f"v{prev.version} overlaps v{nxt.version}")
        out.append(
            CheckResult("V11", V11_NAME, "failed", f"{rule_id}: {'; '.join(problems)}")
            if problems
            else CheckResult(
                "V11", V11_NAME, "passed", f"{rule_id}: {len(specs)} versions, sorted, disjoint"
            )
        )
    return out


# A lease that triggers each rule, used as the base for the property probes. `facts` are the
# required inputs; `timeline` names the optional timeline dates the rule needs (every one is set
# to the version's own first day, so the rule resolves). `agreement_date` and `assessment_date`
# are required by the contract and always supplied. The values are arbitrary: the properties are
# about how the engine responds to CHANGES in them, not about the numbers themselves.
_PROBES: dict[str, tuple[dict[str, str], tuple[str, ...]]] = {
    "vic.bond.maximum": (
        # start_date: a periodic lease, for the version that reads the term (reg 9, 2019).
        {
            "rent_amount": "620.00",
            "rent_period": "week",
            "bond_amount": "2686.67",
            "start_date": "2019-04-03",
        },
        (),
    ),
    "vic.rent_increase.notice_period": ({}, ("notice_date", "increase_effective_date")),
    "vic.rent_increase.frequency": (
        {"start_date": "2020-01-01"},
        ("notice_date", "increase_effective_date"),
    ),
    "vic.bond.lodgement": ({}, ("bond_paid_date",)),
    # No inputs at all: the only thing to drop is the anchor, which must not breach either.
    "vic.rent_increase.covid_suspension": ({}, ("notice_date",)),
    # D32: rules on a lease term. Dropping the term itself must give not_applicable, never breach.
    "vic.bond.not_lodged": ({"bond_lodgement": "not_lodged"}, ()),
    # No start_date: only the reg 9 version (2019) reads the term, and there a missing one gives
    # insufficient_data; in every other version start_date is not an input, so it is not probed.
    "vic.rent.advance": (
        {"rent_amount": "620.00", "rent_period": "week", "advance_rent_amount": "9999.00"},
        (),
    ),
    "vic.rent_increase.term_frequency": ({"increase_interval": "1 month"}, ()),
    "vic.rent_increase.term_notice": ({"increase_notice": "1 day"}, ()),
}


def _timeline(anchor: date, optional: tuple[str, ...], **extra: date) -> Timeline:
    """A timeline anchored on `anchor`, with the optional dates this rule needs."""
    kwargs: dict[str, date] = {"agreement_date": anchor, "assessment_date": date(2026, 9, 28)}
    for name in optional:
        kwargs[name] = anchor
    kwargs.update(extra)
    return Timeline(**kwargs)


def _monotonic(pack: RulePack) -> list[CheckResult]:
    """If a bond of `b` breaches, so does `b + delta`.

    Only `vic.bond.maximum` has a continuous amount to be monotonic in; the date rules get
    their equivalent from the generated golden cases (V12), which walk one day either side of
    every boundary and threshold.
    """
    rule_id = "vic.bond.maximum"
    versions = pack.rules.get(RuleId(rule_id))
    if not versions:
        return [CheckResult("V11", V11_NAME, "not_applicable", f"{rule_id} is not in the pack")]

    engine = Engine(pack)
    out: list[CheckResult] = []
    for compiled in versions:
        spec = compiled.spec
        anchor = spec.effective_from
        threshold = compiled.constants.get("rent_threshold", Decimal("900.00"))
        # Weekly rent just under the threshold, so the rule applies rather than bowing out.
        weekly = (threshold - Decimal("1.00")).quantize(Decimal("0.01"))
        breached_at: Decimal | None = None
        broke = False
        for step in range(0, 40):
            bond = (weekly * 52 / 12 + Decimal(step) * Decimal("25.00")).quantize(Decimal("0.01"))
            facts: dict[str, Fact] = {
                "rent_amount": parse_fact(FieldName("rent_amount"), str(weekly)),
                "rent_period": parse_fact(FieldName("rent_period"), RentPeriod.WEEK.value),
                "bond_amount": parse_fact(FieldName("bond_amount"), str(bond)),
            }
            if "fixed_term_over_5_years" in spec.inputs.derived:
                # A periodic lease, so the version that reads the term applies its cap.
                facts["start_date"] = parse_fact(FieldName("start_date"), anchor.isoformat())
            timeline = _timeline(anchor, ())
            result = next(
                r
                for r in engine.determine(_DOC, facts, timeline, [], mode="evaluation").results
                if r.rule_id == rule_id
            )
            if result.outcome is Outcome.BREACH and breached_at is None:
                breached_at = bond
            if breached_at is not None and result.outcome is not Outcome.BREACH:
                out.append(
                    CheckResult(
                        "V11",
                        V11_NAME,
                        "failed",
                        f"{rule_id} v{spec.version}: {bond} does not breach although "
                        f"{breached_at} does — breach is not monotonic in the bond",
                    )
                )
                broke = True
                break
        if not broke:
            out.append(
                CheckResult(
                    "V11",
                    V11_NAME,
                    "passed",
                    f"{rule_id} v{spec.version}: monotonic in bond_amount"
                    + (f" (first breach at {breached_at})" if breached_at else " (never breaches)"),
                )
            )
    return out


def _missing_input(pack: RulePack) -> list[CheckResult]:
    """Dropping any one required input must never produce BREACH.

    This is the property that matters most to a renter: the tool must never accuse a rental
    provider on the strength of a field it failed to read. The engine answers
    INSUFFICIENT_DATA / missing_input instead, and the report asks the student for the value.

    Both halves are probed: a missing **fact** (bond_amount, start_date) and a missing
    **timeline date** (bond_lodged_date, increase_effective_date), because they travel through
    the engine by different routes and only the first is listed in `inputs.required`.
    """
    engine = Engine(pack)
    out: list[CheckResult] = []
    for rule_id, versions in sorted(pack.rules.items()):
        probe = _PROBES.get(rule_id)
        if probe is None:
            out.append(
                CheckResult("V11", V11_NAME, "inconclusive", f"no probe lease for {rule_id}")
            )
            continue
        base_facts, optional_dates = probe
        bad: list[str] = []
        for compiled in versions:
            anchor = compiled.spec.effective_from
            # Each facts subset with exactly one required fact left out, plus the full set with
            # one optional timeline date left out.
            cases: list[tuple[str, dict[str, str], tuple[str, ...]]] = [
                (f"fact {drop}", {k: v for k, v in base_facts.items() if k != drop}, optional_dates)
                for drop in sorted(base_facts)
            ]
            cases += [
                (
                    f"timeline {drop}",
                    dict(base_facts),
                    tuple(d for d in optional_dates if d != drop),
                )
                for drop in optional_dates
            ]
            for label, facts_in, dates_in in cases:
                facts: dict[str, Fact] = {
                    k: parse_fact(FieldName(k), v) for k, v in facts_in.items()
                }
                timeline = _timeline(anchor, dates_in)
                result = next(
                    r
                    for r in engine.determine(_DOC, facts, timeline, [], mode="evaluation").results
                    if r.rule_id == rule_id
                )
                if result.outcome is Outcome.BREACH:
                    bad.append(f"v{compiled.spec.version} without {label}")
        out.append(
            CheckResult(
                "V11", V11_NAME, "failed", f"{rule_id}: breaches with a missing input: {bad}"
            )
            if bad
            else CheckResult(
                "V11", V11_NAME, "passed", f"{rule_id}: a missing required input never breaches"
            )
        )
    return out


__all__ = ["V1_NAME", "V11_NAME", "check_loads", "check_properties"]
