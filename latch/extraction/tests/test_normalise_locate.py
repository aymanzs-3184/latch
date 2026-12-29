from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import TypeAdapter

from latch.contracts import FIXTURES_DIR, FieldName, PageText, Word
from latch.extraction import normalise
from latch.extraction.locate import locate, renderings
from latch.extraction.normalise import au_date, money, period

GOLDEN = TypeAdapter(list[PageText]).validate_json((FIXTURES_DIR / "pages.json").read_text())


@pytest.mark.parametrize(
    ("printed", "want"),
    [
        ("$2,686.67", "2686.67"),
        ("2686.67 per month", "2686.67"),
        ("AUD 620", "620.00"),
        ("A$620.5", "620.50"),
        ("$ 1,200", "1200.00"),
        ("$620.00 per week, payable on the 1st", "620.00"),
        ("600-650", None),
        ("$600 " + chr(0x2013) + " $650", None),  # en dash range
        ("$620 per week ($2,686.67 per month)", None),
        ("six hundred dollars", None),
        ("26,86", None),
        ("1.2.3", None),
        ("", None),
    ],
)
def test_money(printed, want):
    assert money(printed) == want


@pytest.mark.parametrize(
    ("printed", "want"),
    [
        ("1/3/2024", "2024-03-01"),
        ("01-03-2024", "2024-03-01"),
        ("01.03.24", "2024-03-01"),
        ("1 March 2024", "2024-03-01"),
        ("1st Mar 2024", "2024-03-01"),
        ("1st of March, 2024", "2024-03-01"),
        ("Friday, 1 March 2024", "2024-03-01"),
        ("2024-03-01", "2024-03-01"),
        ("15 Sept 2024", "2024-09-15"),
        ("3/1/2024", "2024-01-03"),  # day-first ALWAYS
        ("31/2/2024", None),
        ("1 Marchish 2024", None),
        ("1/3/2024 to 1/3/2025", None),
        ("March 2024", None),
    ],
)
def test_au_date(printed, want):
    assert au_date(printed) == want


def test_period():
    assert period("calendar_month") == "calendar_month"
    assert period("unknown") is None
    assert period(None) is None
    assert period("monthly") is None


money_values = st.decimals(min_value=Decimal(0), max_value=Decimal(999_999), places=2)
dates = st.dates(min_value=date(2000, 1, 1), max_value=date(2099, 12, 31))


@given(money_values)
def test_money_renderings_round_trip(d):
    canonical = f"{d:.2f}"
    for r in renderings(FieldName.BOND_AMOUNT, canonical):
        assert money(r) == canonical, r


@given(dates)
def test_date_renderings_round_trip(d):
    for r in renderings(FieldName.START_DATE, d.isoformat()):
        assert au_date(r) == d.isoformat(), r


def _page(*tokens: str, page: int = 1) -> PageText:
    words = tuple(
        Word(text=t, x0=i * 0.1, y0=0.1, x1=i * 0.1 + 0.08, y1=0.12) for i, t in enumerate(tokens)
    )
    return PageText(page=page, source="ocr", text=" ".join(tokens), words=words)


def test_locate_golden_fixture():
    for name, v in [
        (FieldName.RENT_AMOUNT, "2686.67"),
        (FieldName.BOND_AMOUNT, "3500.00"),
        (FieldName.AGREEMENT_DATE, "2024-03-01"),
        (FieldName.START_DATE, "2024-03-15"),
        (FieldName.END_DATE, "2025-03-14"),
    ]:
        found, bbox = locate(name, v, GOLDEN)
        assert found and bbox is not None and bbox.page == 1, name


@pytest.mark.parametrize(
    ("tokens", "value", "found"),
    [
        (("Bond:", "$1620.00"), "620.00", False),  # not inside a longer number
        (("Bond:", "$1,620.00"), "620.00", False),
        (("Rent:", "620.50"), "620.00", False),  # whole-dollar form must not eat cents
        (("Rent:", "$620.00"), "620.00", True),
        (("Rent:", "$620"), "620.00", True),
        (("Rent:", "$", "620"), "620.00", True),  # "$ 620" glued
        (("Rent:", "$2,686.67"), "2686.67", True),
        (("Rent:", "$2,686.68"), "2686.67", False),  # strict: no fuzzy match
        (("Rent", "($)", "620", "per", "week"), "620.00", True),  # a bare number after a label
        (("1.", "Rental", "provider", "details"), "1.00", False),  # a list number, not $1
        (("Melbourne", "VIC", "3000"), "3000.00", False),  # a postcode, not a $3,000 bond
        (("Melbourne", "Victoria", "3000"), "3000.00", False),
        (("Bond", "($)", "3000"), "3000.00", True),
        (("Bond:", "$3000"), "3000.00", True),  # with a $ the postcode rule does not apply
        (("Phone:", "[PHONE_1]"), "1.00", False),  # a redaction placeholder's number
    ],
)
def test_locate_money_boundaries(tokens, value, found):
    assert locate(FieldName.RENT_AMOUNT, value, [_page(*tokens)])[0] is found


def test_locate_date_across_words_and_case():
    found, bbox = locate(
        FieldName.START_DATE, "2024-03-01", [_page("from", "1ST", "MARCH", "2024")]
    )
    assert found and bbox is not None
    assert (bbox.x0, bbox.x1) == pytest.approx((0.1, 0.38))


def test_locate_first_page_wins_and_reports_page():
    pages = [_page("nothing", "here"), _page("Bond", "$500.00", page=2)]
    found, bbox = locate(FieldName.BOND_AMOUNT, "500.00", pages)
    assert found and bbox is not None and bbox.page == 2


def test_locate_date_not_inside_longer_number():
    assert not locate(FieldName.START_DATE, "2024-03-01", [_page("11/3/2024")])[0]
    assert not locate(FieldName.START_DATE, "2024-03-01", [_page("1/3/20245")])[0]


# --- lease facts (extract_v2) -------------------------------------------------------------


@pytest.mark.parametrize(
    ("printed", "want"),
    [
        ("every six months", "6 months"),
        ("Rent may be increased every 6 months", "6 months"),
        ("30 days’ written notice", "30 days"),  # noqa: RUF001 — as leases print it
        ("first 6 weeks required upfront", "6 weeks"),
        ("eight weeks of rent", "8 weeks"),
        ("quarterly", "3 months"),
        ("every three months", "3 months"),
        ("Rent increases 10 % every month", "1 month"),
        ("each year", "1 year"),
        ("a fortnight", "2 weeks"),
        ("6-month", "6 months"),
        ("60 clear days", "60 days"),
        ("at any time", "0 days"),
    ],
)
def test_duration(printed: str, want: str):
    assert normalise.duration(printed) == want


@pytest.mark.parametrize(
    "printed",
    [
        "every 6 months with 30 days notice",  # two durations: the model must split them
        "10 business days",  # not a fixed number of calendar days
        "One ordinary rent period",
        "immediately",
        "",
    ],
)
def test_duration_rejects(printed: str):
    assert normalise.duration(printed) is None


def test_money_total():
    assert normalise.money_total(["$600", "$500.50"]) == "1100.50"
    assert normalise.money_total(["$1,600"]) == "1600.00"
    assert normalise.money_total([]) is None
    assert normalise.money_total(["$600", None]) is None
    assert normalise.money_total(["$600", "six hundred"]) is None


def test_has_currency():
    assert normalise.has_currency("$7,350")
    assert normalise.has_currency("AUD 620")
    assert not normalise.has_currency("first 6 weeks")


@pytest.mark.parametrize(
    ("v", "want"), [("not_lodged", "not_lodged"), ("lodged", "lodged"), ("not_stated", None),
                    (None, None), ("maybe", None)],
)  # fmt: skip
def test_bond_lodgement(v: str | None, want: str | None):
    assert normalise.bond_lodgement(v) == want
