"""The decision ladder, one test per step, plus the sample-lease story end to end."""

import json
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from latch.contracts import (
    FIXTURES_DIR,
    ClauseLabel,
    Determination,
    Fact,
    Mode,
    Outcome,
    RentPeriod,
    RuleResult,
    Timeline,
)
from latch.contracts.ports import RuleEngine
from latch.rules.engine import Engine
from latch.rules.tests.factories import bond_rule, make_pack, verified_rule

DOC = UUID("00000000-0000-4000-8000-000000000001")
# The sample lease: $2,686.67 per calendar month, $3,500.00 bond.
LEASE: dict[str, Fact] = {
    "rent_amount": D("2686.67"),
    "rent_period": RentPeriod.CALENDAR_MONTH,
    "bond_amount": D("3500.00"),
}
TIMELINE = Timeline(agreement_date=date(2024, 3, 1), assessment_date=date(2024, 3, 20))
LABELS = [
    ClauseLabel.model_validate(x)
    for x in json.loads((FIXTURES_DIR / "labels.json").read_text(encoding="utf-8"))
]


def run(
    pack_dir: Path,
    facts: dict[str, Fact] = LEASE,
    timeline: Timeline = TIMELINE,
    *,
    mode: Mode = "evaluation",
    rule: dict[str, Any] | None = None,
    labels: list[ClauseLabel] | None = None,
) -> Determination:
    engine = Engine(make_pack(pack_dir, rule or bond_rule()))
    return engine.determine(DOC, facts, timeline, labels or [], mode=mode)


def only_result(d: Determination) -> RuleResult:
    (r,) = d.results
    return r


# --- The sample lease -------------------------------------------------------------------


def test_sample_lease_is_a_bond_breach(tmp_path):
    d = run(tmp_path, labels=LABELS)
    r = only_result(d)
    assert (r.outcome, r.reason_code, r.rule_version) == (Outcome.BREACH, "breach", 1)
    # cap = weekly rent * 52/12 = the lease's own monthly rent
    assert r.computed == {"weekly_rent": "620.00", "cap": "2686.67"}
    assert r.inputs == {
        "bond_amount": "3500.00",
        "rent_amount": "2686.67",
        "rent_period": "calendar_month",
    }
    assert r.params == {"bond_amount": "3500.00", "cap": "2686.67"}
    assert r.message_key == "rule.vic.bond.maximum.breach"
    assert r.citation is not None and r.citation.pending_review

    # Same flags as the golden fixture: the rule breach, then the carpet-cleaning clause.
    golden = Determination.model_validate_json(
        (FIXTURES_DIR / "determination_breach.json").read_text(encoding="utf-8")
    )
    assert [(f.flag_id, f.outcome, f.message_key) for f in d.flags] == [
        (f.flag_id, f.outcome, f.message_key) for f in golden.flags
    ]


def test_satisfies_port(tmp_path):
    engine = Engine(make_pack(tmp_path, bond_rule()))
    assert isinstance(engine, RuleEngine)
    assert not getattr(engine, "IS_STUB", False)


def test_deterministic(tmp_path):
    a = run(tmp_path, labels=LABELS).model_dump_json()
    b = run(tmp_path, labels=LABELS).model_dump_json()
    assert a == b


# --- The ladder, step by step -----------------------------------------------------------


def test_step1_missing_anchor(tmp_path):
    rule = bond_rule(temporal_anchor="bond_paid_date")  # timeline has no bond_paid_date
    r = only_result(run(tmp_path, rule=rule))
    assert (r.outcome, r.reason_code) == (
        Outcome.INSUFFICIENT_DATA,
        "missing_anchor:bond_paid_date",
    )
    assert r.rule_version is None


def test_step2_no_version_in_force(tmp_path):
    before_law = Timeline(agreement_date=date(2021, 3, 28), assessment_date=date(2024, 1, 1))
    r = only_result(run(tmp_path, timeline=before_law))
    assert (r.outcome, r.reason_code) == (Outcome.NOT_ASSESSED, "no_version_in_force")


def test_step3_disabled_in_production(tmp_path):
    d = run(tmp_path, mode="production")
    r = only_result(d)
    assert (r.outcome, r.reason_code, r.enabled) == (Outcome.NOT_ASSESSED, "disabled", False)
    assert d.flags == ()  # no breach reaches a student from an unreviewed rule


def test_step3_enabled_rule_flags_in_production(tmp_path):
    d = run(tmp_path, mode="production", rule=verified_rule(tmp_path))
    r = only_result(d)
    assert r.outcome is Outcome.BREACH
    assert [f.flag_id for f in d.flags] == ["rule:vic.bond.maximum@1"]
    # A machine-verified citation isn't pending review.
    assert r.citation is not None and not r.citation.pending_review
    assert r.citation.act_id == "rta1997vic"


@pytest.mark.parametrize(
    ("drop", "missing"),
    [("bond_amount", "bond_amount"), ("rent_period", "weekly_rent")],
)
def test_step4_missing_input(tmp_path, drop, missing):
    facts = {k: v for k, v in LEASE.items() if k != drop}
    r = only_result(run(tmp_path, facts=facts))
    assert (r.outcome, r.reason_code) == (Outcome.INSUFFICIENT_DATA, f"missing_input:{missing}")


def _term_rule() -> dict[str, Any]:
    """A rule on a lease term: rent may go up no more often than every 12 months."""
    return bond_rule(
        id="vic.rent_increase.term_frequency",
        inputs={"stated": ["increase_interval"], "derived": ["increase_interval_months"]},
        constants={"min_months_between": {"value": "12", "status": "PENDING_LEGAL_REVIEW"}},
        not_applicable_when=None,
        compute={},
        tolerance="0.00",
        breach_when="increase_interval_months < min_months_between",
        params=["increase_interval", "min_months_between"],
    )


def test_step4a_a_term_the_lease_does_not_state_does_not_apply(tmp_path):
    r = only_result(run(tmp_path, rule=_term_rule()))
    assert (r.outcome, r.reason_code) == (Outcome.NOT_APPLICABLE, "not_stated")


@pytest.mark.parametrize(
    ("interval", "outcome"), [("6 months", Outcome.BREACH), ("12 months", Outcome.COMPLIANT)]
)
def test_step4a_a_stated_term_is_checked(tmp_path, interval, outcome):
    r = only_result(
        run(tmp_path, facts={**LEASE, "increase_interval": interval}, rule=_term_rule())
    )
    assert r.outcome is outcome
    assert r.inputs == {"increase_interval": interval}
    assert r.params["increase_interval"] == interval


def test_optional_inputs_are_params_when_present(tmp_path):
    rule = bond_rule(
        inputs={
            "required": ["bond_amount"],
            "derived": ["weekly_rent", "total_security"],
            "optional": ["other_security_amount"],
        },
        breach_when="total_security > cap + tolerance",
        params=["bond_amount", "other_security_amount", "total_security", "cap"],
    )
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    plain = only_result(run(tmp_path / "a", rule=rule))
    assert "other_security_amount" not in plain.params
    pet = {**LEASE, "bond_amount": D("2000.00"), "other_security_amount": D("1000.00")}
    r = only_result(run(tmp_path / "b", facts=pet, rule=rule))
    assert r.outcome is Outcome.BREACH  # 2000 alone is under the 2686.67 cap; 3000 is not
    assert (r.params["other_security_amount"], r.params["total_security"]) == ("1000.00", "3000.00")


def test_step5_not_applicable_above_threshold(tmp_path):
    expensive = {**LEASE, "rent_amount": D("1000.00"), "rent_period": RentPeriod.WEEK}
    r = only_result(run(tmp_path, facts=expensive))
    assert (r.outcome, r.reason_code) == (Outcome.NOT_APPLICABLE, "not_applicable")


def _long_lease_rule() -> dict[str, Any]:
    """The 2019 shape: $760 for a 5-year-plus lease in the long standard form, $350 otherwise,
    and the lease cannot say which form it is (vic.bond.maximum v2, P5.1)."""
    return bond_rule(
        effective_from="2019-04-03",
        effective_to="2021-03-29",
        inputs={"required": ["bond_amount"], "derived": ["weekly_rent", "fixed_term_over_5_years"]},
        constants={
            "rent_threshold": {"value": "350.00", "status": "PENDING_LEGAL_REVIEW"},
            "long_lease_threshold": {"value": "760.00", "status": "PENDING_LEGAL_REVIEW"},
        },
        not_applicable_when=(
            "weekly_rent > (long_lease_threshold if fixed_term_over_5_years else rent_threshold)"
        ),
        undetermined_when="fixed_term_over_5_years and weekly_rent > rent_threshold",
    )


LONG_TIMELINE = Timeline(agreement_date=date(2019, 6, 1), assessment_date=date(2024, 3, 20))


@pytest.mark.parametrize(
    ("weekly", "end", "outcome", "reason"),
    [
        # 6-year fixed term: the threshold depends on a form the lease does not name.
        ("350.00", "2025-06-30", Outcome.BREACH, "breach"),  # cap applies under both forms
        ("350.01", "2025-06-30", Outcome.INSUFFICIENT_DATA, "undetermined"),
        ("760.00", "2025-06-30", Outcome.INSUFFICIENT_DATA, "undetermined"),
        ("760.01", "2025-06-30", Outcome.NOT_APPLICABLE, "not_applicable"),  # neither form
        # exactly 5 years (last day included) is not "more than 5 years": $350 alone.
        ("350.01", "2024-06-30", Outcome.NOT_APPLICABLE, "not_applicable"),
        ("350.00", "2024-06-30", Outcome.BREACH, "breach"),
        # periodic: $350 alone.
        ("400.00", None, Outcome.NOT_APPLICABLE, "not_applicable"),
    ],
)
def test_step5b_undetermined_when_the_law_turns_on_an_unstated_fact(
    tmp_path, weekly, end, outcome, reason
):
    facts: dict[str, Fact] = {
        "rent_amount": D(weekly),
        "rent_period": RentPeriod.WEEK,
        "bond_amount": D("99999.00"),  # far over any cap, so "applies" means "breach"
        "start_date": date(2019, 7, 1),
    }
    if end is not None:
        facts["end_date"] = date.fromisoformat(end)
    r = only_result(run(tmp_path, facts=facts, timeline=LONG_TIMELINE, rule=_long_lease_rule()))
    assert (r.outcome, r.reason_code) == (outcome, reason)


def test_step5b_needs_the_start_date_when_the_rule_reads_the_term(tmp_path):
    facts = {**LEASE, "end_date": date(2030, 1, 1)}
    r = only_result(run(tmp_path, facts=facts, timeline=LONG_TIMELINE, rule=_long_lease_rule()))
    assert (r.outcome, r.reason_code) == (
        Outcome.INSUFFICIENT_DATA,
        "missing_input:fixed_term_over_5_years",
    )
    assert r.outcome is not Outcome.BREACH


@pytest.mark.parametrize(
    ("bond", "outcome"),
    [
        ("2686.67", Outcome.COMPLIANT),  # exactly one month
        ("2696.67", Outcome.COMPLIANT),  # cap + tolerance, still inside
        ("2696.68", Outcome.BREACH),  # one cent over
    ],
)
def test_steps6_7_tolerance_edges(tmp_path, bond, outcome):
    r = only_result(run(tmp_path, facts={**LEASE, "bond_amount": D(bond)}))
    assert r.outcome is outcome


def test_evaluation_error_only_knocks_out_that_rule(tmp_path):
    bad = bond_rule(compute={"cap": "weekly_rent / 0"})
    r = only_result(run(tmp_path, rule=bad))
    assert (r.outcome, r.reason_code) == (Outcome.NOT_ASSESSED, "evaluation_error")


def test_enum_facts_compare_as_text(tmp_path):
    rule = bond_rule(
        inputs={"required": ["bond_amount", "rent_period"], "derived": ["weekly_rent"]},
        breach_when='rent_period == "calendar_month" and bond_amount > cap + tolerance',
    )
    assert only_result(run(tmp_path, rule=rule)).outcome is Outcome.BREACH


def test_classifier_flags_come_after_rule_flags(tmp_path):
    d = run(tmp_path, labels=LABELS)
    assert [f.origin for f in d.flags] == ["rule", "classifier"]
    assert d.flags[1].outcome is Outcome.REVIEW
