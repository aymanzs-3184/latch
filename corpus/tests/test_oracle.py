"""Oracle: hand-worked cases, with a tiny fake answer key and pack (no files read)."""

from datetime import date
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

import pytest
import yaml

from corpus.oracle import Oracle, PackVersion, read_pack_versions
from corpus.oracle_params import OracleParams
from corpus.sample import CaseSpec, business_days_after
from latch.contracts import Era, Outcome, TimelineInput

PARAMS = OracleParams(
    versions={
        "vic.bond.maximum": [
            {"from": "2011-01-01", "to": "2021-03-29", "rent_threshold": None,
             "cap_months": "1", "tolerance": "10.00"},
            {"from": "2021-03-29", "to": None, "rent_threshold": "900.00",
             "cap_months": "1", "tolerance": "10.00"},
        ],
        "vic.bond.lodgement": [
            {"from": "2011-01-01", "to": None, "lodge_within_business_days": "10"}
        ],
        "vic.rent_increase.notice_period": [
            {"from": "2011-01-01", "to": "2025-11-25", "min_notice_days": "60"},
            {"from": "2025-11-25", "to": None, "min_notice_days": "90"},
        ],
        "vic.rent_increase.frequency": [
            {"from": "2019-06-19", "to": None, "min_months_between": "12"}
        ],
        "vic.rent_increase.covid_suspension": [{"from": "2020-03-29", "to": "2021-03-28"}],
    },
    origin={},
)  # fmt: skip

PACK = {
    "vic.bond.maximum": [
        PackVersion("vic.bond.maximum", 1, date(2011, 1, 1), date(2021, 3, 29)),
        PackVersion("vic.bond.maximum", 2, date(2021, 3, 29), None),
    ],
    "vic.bond.lodgement": [PackVersion("vic.bond.lodgement", 1, date(2011, 1, 1), None)],
    "vic.rent_increase.notice_period": [
        PackVersion("vic.rent_increase.notice_period", 1, date(2011, 1, 1), date(2025, 11, 25)),
        PackVersion("vic.rent_increase.notice_period", 2, date(2025, 11, 25), None),
    ],
    "vic.rent_increase.frequency": [
        PackVersion("vic.rent_increase.frequency", 3, date(2021, 3, 29), None)
    ],
    "vic.rent_increase.covid_suspension": [
        PackVersion("vic.rent_increase.covid_suspension", 1, date(2020, 3, 29), date(2021, 3, 28))
    ],
}

ORACLE = Oracle(PARAMS, PACK)


def _spec(**changes: object) -> CaseSpec:
    base = CaseSpec(
        base_id="syn-test",
        seed=0,
        era=Era.FROM_2021,
        agreement_date=date(2023, 5, 1),
        start_date=date(2023, 5, 8),
        end_date=None,
        rent_period="week",
        rent_amount=Decimal("500.00"),
        bond_amount=Decimal("2166.67"),  # 500 x 52 / 12
        timeline=TimelineInput(),
    )
    for key, value in changes.items():
        setattr(base, key, value)
    return base


def _outcome(rule_id: str, spec: CaseSpec) -> tuple[Outcome, int | None] | None:
    found = ORACLE.expected(spec).get(rule_id)  # type: ignore[call-overload]  # RuleId is a str
    return (found.outcome, found.rule_version) if found else None


class TestBondMaximum:
    def test_exactly_one_month_is_compliant(self) -> None:
        assert _outcome("vic.bond.maximum", _spec()) == (Outcome.COMPLIANT, 2)

    def test_tolerance_band_is_not_a_breach(self) -> None:
        spec = _spec(bond_amount=Decimal("2176.67"))  # cap + $10.00 exactly
        assert _outcome("vic.bond.maximum", spec) == (Outcome.COMPLIANT, 2)

    def test_one_cent_past_the_band_is_a_breach(self) -> None:
        spec = _spec(bond_amount=Decimal("2176.68"))
        assert _outcome("vic.bond.maximum", spec) == (Outcome.BREACH, 2)

    def test_monthly_rent_cap_is_the_printed_month(self) -> None:
        spec = _spec(rent_period="calendar_month", rent_amount=Decimal("2686.67"),
                     bond_amount=Decimal("2696.67"))  # fmt: skip
        assert _outcome("vic.bond.maximum", spec) == (Outcome.COMPLIANT, 2)

    def test_rent_above_threshold_is_not_applicable(self) -> None:
        spec = _spec(rent_amount=Decimal("900.01"), bond_amount=Decimal("9000"))
        assert _outcome("vic.bond.maximum", spec) == (Outcome.NOT_APPLICABLE, 2)

    def test_a_null_value_in_the_key_means_no_expectation(self) -> None:
        spec = _spec(agreement_date=date(2020, 1, 1), era=Era.PRE_2021)
        assert _outcome("vic.bond.maximum", spec) is None

    def test_no_version_in_force_before_the_pack_starts(self) -> None:
        spec = _spec(agreement_date=date(2010, 6, 1), era=Era.PRE_2021)
        assert _outcome("vic.bond.maximum", spec) == (Outcome.NOT_ASSESSED, None)


class TestBondLodgement:
    def test_no_bond_paid_date_is_insufficient_data(self) -> None:
        assert _outcome("vic.bond.lodgement", _spec()) == (Outcome.INSUFFICIENT_DATA, None)

    def test_the_tenth_business_day_complies_and_skips_a_public_holiday(self) -> None:
        paid = date(2024, 12, 20)  # Friday; Christmas and Boxing Day fall in the window
        assert business_days_after(paid, 10) == date(2025, 1, 8)
        spec = _spec(timeline=TimelineInput(bond_paid_date=paid, bond_lodged_date=date(2025, 1, 8)))
        assert _outcome("vic.bond.lodgement", spec) == (Outcome.COMPLIANT, 1)

    def test_one_business_day_late_is_a_breach(self) -> None:
        paid = date(2024, 12, 20)
        spec = _spec(timeline=TimelineInput(bond_paid_date=paid, bond_lodged_date=date(2025, 1, 9)))
        assert _outcome("vic.bond.lodgement", spec) == (Outcome.BREACH, 1)


class TestRentIncrease:
    @pytest.mark.parametrize(
        ("notice", "increase", "want"),
        [
            (date(2025, 12, 1), date(2026, 3, 1), Outcome.COMPLIANT),  # exactly 90 days
            (date(2025, 12, 1), date(2026, 2, 28), Outcome.BREACH),  # 89 days
            (date(2025, 11, 24), date(2026, 1, 23), Outcome.COMPLIANT),  # old law: 60 days
        ],
    )
    def test_notice_period_version_by_notice_date(
        self, notice: date, increase: date, want: Outcome
    ) -> None:
        spec = _spec(timeline=TimelineInput(notice_date=notice, increase_effective_date=increase))
        version = 2 if notice >= date(2025, 11, 25) else 1
        assert _outcome("vic.rent_increase.notice_period", spec) == (want, version)

    def test_frequency_clamps_to_the_end_of_a_short_month(self) -> None:
        start = date(2023, 1, 31)
        ok = TimelineInput(notice_date=date(2023, 10, 1), increase_effective_date=date(2024, 1, 31))
        early = TimelineInput(
            notice_date=date(2023, 10, 1), increase_effective_date=date(2024, 1, 30)
        )
        assert _outcome("vic.rent_increase.frequency", _spec(start_date=start, timeline=ok)) == (
            Outcome.COMPLIANT,
            3,
        )
        assert _outcome("vic.rent_increase.frequency", _spec(start_date=start, timeline=early)) == (
            Outcome.BREACH,
            3,
        )


class TestCovidSuspension:
    """s 539(2): any notice of a rent increase given in the window breaches (D23)."""

    @pytest.mark.parametrize("day", [date(2020, 3, 29), date(2020, 6, 1), date(2021, 3, 27)])
    def test_a_notice_inside_the_window_breaches(self, day: date) -> None:
        spec = _spec(timeline=TimelineInput(notice_date=day))
        assert _outcome("vic.rent_increase.covid_suspension", spec) == (Outcome.BREACH, 1)

    @pytest.mark.parametrize("day", [date(2020, 3, 28), date(2021, 3, 28)])
    def test_a_notice_outside_it_is_not_assessed(self, day: date) -> None:
        spec = _spec(timeline=TimelineInput(notice_date=day))
        assert _outcome("vic.rent_increase.covid_suspension", spec) == (Outcome.NOT_ASSESSED, None)

    def test_no_notice_is_insufficient_data(self) -> None:
        assert _outcome("vic.rent_increase.covid_suspension", _spec()) == (
            Outcome.INSUFFICIENT_DATA,
            None,
        )


class TestLongLeaseThreshold:
    """reg 9 RTR 2019 (P5.1): $760 for a 5-year-plus lease, but only in the long standard form."""

    row = {  # noqa: RUF012  # read-only test data
        "from": "2019-04-03",
        "to": "2021-03-29",
        "rent_threshold": "350.00",
        "long_lease_threshold": "760.00",
        "cap_months": "1",
        "tolerance": "10.00",
    }
    reg9 = Oracle(
        OracleParams(versions={"vic.bond.maximum": [row]}, origin={}),
        {"vic.bond.maximum": [PackVersion("vic.bond.maximum", 2, date(2019, 4, 3), None)]},
    )

    def _lease(self, weekly: str, end: date | None) -> CaseSpec:
        return _spec(
            agreement_date=date(2019, 6, 1),
            start_date=date(2019, 7, 1),
            end_date=end,
            rent_amount=Decimal(weekly),
            bond_amount=Decimal("99999.00"),
        )

    @pytest.mark.parametrize(
        ("weekly", "end", "outcome"),
        [
            ("350.00", date(2025, 6, 30), Outcome.BREACH),  # capped under either form
            ("350.01", date(2025, 6, 30), Outcome.INSUFFICIENT_DATA),  # the form decides
            ("760.00", date(2025, 6, 30), Outcome.INSUFFICIENT_DATA),
            ("760.01", date(2025, 6, 30), Outcome.NOT_APPLICABLE),  # capped under neither
            ("350.01", date(2024, 6, 30), Outcome.NOT_APPLICABLE),  # exactly 5 years
            ("350.01", None, Outcome.NOT_APPLICABLE),  # periodic
        ],
    )
    def test_the_threshold_follows_the_term(
        self, weekly: str, end: date | None, outcome: Outcome
    ) -> None:
        found = self.reg9.expected(self._lease(weekly, end))["vic.bond.maximum"]  # type: ignore[index]  # RuleId is a str
        assert found.outcome is outcome


def test_pack_versions_are_read_as_data() -> None:
    """The real pack: every rule has versions, oldest first, with no overlaps, and a gap only
    where rulegen/targets.yaml records a displaced period for that rule (D21: the COVID-19
    rent-increase suspension, during which no rent-increase rule version is in force)."""
    pack = read_pack_versions()
    # The pack also holds the clause-fact rules (D32), which the synthetic leases don't print,
    # so the oracle doesn't judge them. Every rule the oracle does judge must be in the pack.
    assert set(PACK) <= set(pack)
    for rule_id, versions in pack.items():
        allowed = _displaced(rule_id)
        for earlier, later in pairwise(versions):
            assert earlier.end is not None
            assert earlier.end == later.start or (earlier.end, later.start) in allowed


ROOT = Path(__file__).resolve().parents[2]


def _displaced(rule_id: str) -> set[tuple[date, date]]:
    """(from, to) of each displaced period targets.yaml records for `rule_id`, read as data."""
    raw = yaml.safe_load((ROOT / "rulegen" / "targets.yaml").read_text(encoding="utf-8"))
    entry = raw["rules"].get(rule_id, {})
    return {(_as_date(d["from"]), _as_date(d["to"])) for d in entry.get("displaced_periods", [])}


def _as_date(value: object) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))
