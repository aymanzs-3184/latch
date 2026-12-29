from datetime import date
from decimal import Decimal as D

import pytest

from latch.contracts import (
    ClauseCategory,
    ClauseLabel,
    ConcernCode,
    Outcome,
    RentPeriod,
    Risk,
    Severity,
)
from latch.rules.derive import derive
from latch.rules.messages import required_message_keys
from latch.rules.review import CONCERN_SEVERITY, flags_from_labels
from latch.rules.tests.factories import bond_rule, make_pack

# --- derive -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("amount", "period", "weekly"),
    [
        ("620.00", RentPeriod.WEEK, D("620.00")),
        ("1240.00", RentPeriod.FORTNIGHT, D("620.00")),
        ("2686.67", RentPeriod.CALENDAR_MONTH, D("2686.67") * 12 / 52),
        ("2686.67", "calendar_month", D("2686.67") * 12 / 52),  # plain string works too
    ],
)
def test_weekly_rent(amount, period, weekly):
    assert derive({"rent_amount": D(amount), "rent_period": period}) == {"weekly_rent": weekly}


def test_monthly_round_trip_keeps_full_precision():
    """weekly * 52/12 must give back the printed monthly rent, to the cent."""
    weekly = derive({"rent_amount": D("2686.67"), "rent_period": "calendar_month"})["weekly_rent"]
    assert isinstance(weekly, D)
    assert (weekly * 52 / 12).quantize(D("0.01")) == D("2686.67")


@pytest.mark.parametrize(
    "facts", [{}, {"rent_amount": D("620.00")}, {"rent_period": RentPeriod.WEEK}]
)
def test_nothing_derived_without_both_facts(facts):
    assert derive(facts) == {}


# --- derive: lease facts (contract 1.5.0) ----------------------------------------------


def test_total_security_is_the_bond_plus_other_deposits():
    assert derive({"bond_amount": D("1600.00")})["total_security"] == D("1600.00")
    both = {"bond_amount": D("1600.00"), "other_security_amount": D("600.00")}
    assert derive(both)["total_security"] == D("2200.00")
    assert "total_security" not in derive({"other_security_amount": D("600.00")})


@pytest.mark.parametrize(
    ("facts", "want"),
    [
        ({"advance_rent_amount": D("7350.00")}, D("7350.00")),  # printed amount: no rent needed
        ({"advance_rent_period": "6 weeks", "rent_amount": D("550.00"), "rent_period": "week"},
         D("3300.00")),
        ({"advance_rent_period": "3 months", "rent_amount": D("2450.00"),
          "rent_period": "calendar_month"}, D("2450.00") * 12 / 52 * 52 / 12 * 3),
        ({"advance_rent_period": "14 days", "rent_amount": D("700.00"), "rent_period": "week"},
         D("1400.00")),
    ],
)  # fmt: skip
def test_advance_rent(facts, want):
    assert derive(facts)["advance_rent"] == want


def test_advance_rent_period_needs_the_rent():
    assert "advance_rent" not in derive({"advance_rent_period": "6 weeks"})


@pytest.mark.parametrize(
    ("interval", "months"),
    [("6 months", D(6)), ("1 year", D(12)), ("0 days", D(0)), ("30 days", D(30) * 12 / 365),
     ("52 weeks", D(364) * 12 / 365)],
)  # fmt: skip
def test_increase_interval_months(interval, months):
    assert derive({"increase_interval": interval})["increase_interval_months"] == months


def test_52_weeks_is_less_than_12_months():
    assert derive({"increase_interval": "52 weeks"})["increase_interval_months"] < 12


@pytest.mark.parametrize(
    ("notice", "days"),
    [("30 days", D(30)), ("2 weeks", D(14)), ("2 months", D(730) / 12), ("1 year", D(365))],
)
def test_increase_notice_days(notice, days):
    assert derive({"increase_notice": notice})["increase_notice_days"] == days


def test_two_months_notice_is_never_read_as_under_60_days():
    assert derive({"increase_notice": "2 months"})["increase_notice_days"] > 60


# --- review flags -----------------------------------------------------------------------


def label(
    clause_id: str, category: ClauseCategory, risk: Risk, concern: ConcernCode | None = None
) -> ClauseLabel:
    return ClauseLabel(
        clause_id=clause_id,
        category=category,
        risk=risk,
        category_scores={category: 1.0},
        risk_score=0.9 if risk is Risk.REVIEW else 0.1,
        model_id="test",
        concern=concern,
    )


def test_review_flags():
    labels = [
        label("c0009", ClauseCategory.OTHER, Risk.REVIEW),
        label("c0002", ClauseCategory.FEES, Risk.REVIEW),
        label("c0001", ClauseCategory.BOND, Risk.OK),  # ok -> no flag
    ]
    flags = flags_from_labels(labels)
    assert [f.flag_id for f in flags] == ["clause:c0002", "clause:c0009"]  # sorted
    assert [f.severity for f in flags] == [Severity.MEDIUM, Severity.LOW]
    assert all(f.outcome is Outcome.REVIEW and f.origin == "classifier" for f in flags)
    assert flags[0].message_key == "clause.fees.review"
    assert flags[0].params == {"category": "fees"}


def test_a_concern_picks_the_message_and_the_severity():
    flags = flags_from_labels(
        [
            label("c0003", ClauseCategory.OTHER, Risk.REVIEW, ConcernCode.RIGHTS_WAIVER),
            label("c0004", ClauseCategory.FEES, Risk.REVIEW, ConcernCode.ADVANCE_RENT),
        ]
    )
    assert [f.message_key for f in flags] == [
        "clause.concern.rights_waiver.review",
        "clause.concern.advance_rent.review",
    ]
    assert [f.severity for f in flags] == [Severity.HIGH, Severity.MEDIUM]
    assert flags[0].params == {"category": "other", "concern": "rights_waiver"}
    assert all(f.outcome is Outcome.REVIEW for f in flags)  # a concern never makes a breach


def test_every_concern_has_a_severity():
    assert set(CONCERN_SEVERITY) == set(ConcernCode)


# --- message keys -----------------------------------------------------------------------


def test_required_message_keys(tmp_path):
    keys = required_message_keys(make_pack(tmp_path, bond_rule()))
    assert "rule.vic.bond.maximum.breach" in keys
    assert "rule.vic.bond.maximum.not_assessed" in keys
    assert "rule.vic.bond.maximum.review" not in keys  # rules never emit REVIEW
    assert {f"clause.{c.value}.review" for c in ClauseCategory} <= keys
    assert {f"clause.concern.{c.value}.review" for c in ConcernCode} <= keys
    assert len(keys) == 5 + len(ClauseCategory) + len(ConcernCode)


@pytest.mark.parametrize(
    ("start", "end", "over"),
    [
        (date(2019, 7, 1), date(2024, 6, 30), False),  # exactly 5 years, both days included
        (date(2019, 7, 1), date(2024, 7, 1), True),  # 5 years and a day
        (date(2020, 2, 29), date(2025, 2, 27), False),
        (date(2020, 2, 29), date(2025, 2, 28), True),  # 29 Feb -> 28 Feb anniversary
        (date(2019, 7, 1), None, False),  # periodic
    ],
)
def test_fixed_term_over_5_years(start, end, over):
    facts = {"start_date": start} | ({"end_date": end} if end else {})
    assert derive(facts)["fixed_term_over_5_years"] is over


def test_no_term_without_a_start_date():
    assert "fixed_term_over_5_years" not in derive({"end_date": date(2030, 1, 1)})
