from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from latch.contracts import (
    BondLodgement,
    FieldName,
    RentPeriod,
    canonical,
    parse_fact,
    split_duration,
    to_money,
)
from latch.contracts.types import DurationUnit

MONEY_FIELDS = [FieldName.RENT_AMOUNT, FieldName.BOND_AMOUNT]
DATE_FIELDS = [FieldName.AGREEMENT_DATE, FieldName.START_DATE, FieldName.END_DATE]

money_strings = st.decimals(
    min_value=0, max_value=Decimal("9999999999.99"), allow_nan=False, allow_infinity=False
).map(str)


@given(v=money_strings, name=st.sampled_from(MONEY_FIELDS))
def test_money_canonical_idempotent(v: str, name: FieldName):
    once = canonical(name, v)
    assert canonical(name, once) == once
    assert once.count(".") == 1
    assert len(once.split(".")[1]) == 2


@given(d=st.dates(), name=st.sampled_from(DATE_FIELDS))
def test_date_canonical_idempotent(d: date, name: FieldName):
    once = canonical(name, d.isoformat())
    assert canonical(name, once) == once == d.isoformat()


@pytest.mark.parametrize("p", list(RentPeriod))
def test_enum_canonical(p: RentPeriod):
    assert canonical(FieldName.RENT_PERIOD, p.value) == p.value
    assert parse_fact(FieldName.RENT_PERIOD, p.value) is p


@pytest.mark.parametrize("bad", ["$620", "1,000", "-1", "NaN", "Infinity", "", "abc", "sNaN"])
def test_money_rejects(bad: str):
    with pytest.raises(ValueError):
        to_money(bad)
    with pytest.raises(ValueError):
        canonical(FieldName.BOND_AMOUNT, bad)


def test_money_rounds_half_up():
    assert to_money("620.005") == Decimal("620.01")
    assert to_money("620.5") == Decimal("620.50")
    assert canonical(FieldName.RENT_AMOUNT, "620") == "620.00"


@pytest.mark.parametrize("bad", ["2024-02-30", "2023-02-29", "01/03/2024", "yesterday"])
def test_dates_reject(bad: str):
    with pytest.raises(ValueError):
        canonical(FieldName.AGREEMENT_DATE, bad)


def test_rent_period_rejects_unknown():
    with pytest.raises(ValueError):
        canonical(FieldName.RENT_PERIOD, "monthly")


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("6 weeks", "6 weeks"),
        ("6 week", "6 weeks"),
        ("1 months", "1 month"),
        ("0 day", "0 days"),
        ("12 month", "12 months"),
        ("1 year", "1 year"),
    ],
)
def test_duration_canonical(raw: str, want: str):
    assert canonical(FieldName.INCREASE_INTERVAL, raw) == want
    assert parse_fact(FieldName.ADVANCE_RENT_PERIOD, raw) == want


@pytest.mark.parametrize(
    "bad",
    [
        "six weeks",
        "6",
        "6  weeks",
        "-1 weeks",
        "1.5 months",
        "6 fortnights",
        "quarterly",
        "",
        "6 weekss",
        "٣ days",
    ],
)
def test_duration_rejects(bad: str):
    with pytest.raises(ValueError):
        canonical(FieldName.INCREASE_NOTICE, bad)


def test_split_duration():
    assert split_duration("30 days") == (30, DurationUnit.DAY)


@pytest.mark.parametrize("v", list(BondLodgement))
def test_bond_lodgement_enum(v: BondLodgement):
    assert canonical(FieldName.BOND_LODGEMENT, v.value) == v.value
    assert parse_fact(FieldName.BOND_LODGEMENT, v.value) is v


def test_enum_options_are_per_field():
    with pytest.raises(ValueError):
        canonical(FieldName.BOND_LODGEMENT, "week")
    with pytest.raises(ValueError):
        canonical(FieldName.RENT_PERIOD, "not_lodged")
