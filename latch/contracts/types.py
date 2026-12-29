"""Ids, enums, Money, field kinds and the one canonical value format."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Final, Literal, NewType

from pydantic import Field, PlainSerializer

CONTRACT_VERSION: Final = "1.5.0"

SectionId = NewType("SectionId", str)  # "31", "44", "91ZZA" — no "s" prefix, no subsection
RuleId = NewType("RuleId", str)  # "vic.bond.maximum"
ClauseId = NewType("ClauseId", str)  # "c0007" — zero-padded ordinal within a document
Locale = Literal["en", "zh-Hans"]
Mode = Literal["production", "evaluation"]

CENT: Final = Decimal("0.01")


def to_money(v: str | Decimal | int) -> Decimal:
    """Parse a plain decimal string ('620', '620.5', '620.00') to 2dp dollars, half-up.

    Does NOT accept '$' or ','; free-text parsing belongs to latch.extraction.
    """
    try:
        d = Decimal(str(v))
    except InvalidOperation as e:
        raise ValueError(f"not a decimal: {v!r}") from e
    if not d.is_finite() or d < 0:
        raise ValueError(f"invalid money: {v!r}")
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


Money = Annotated[
    Decimal,
    Field(ge=0, max_digits=12, decimal_places=2),
    PlainSerializer(lambda d: f"{d:.2f}", return_type=str, when_used="json"),
]


class Outcome(StrEnum):
    COMPLIANT = "compliant"
    BREACH = "breach"  # rule engine only
    REVIEW = "review"  # "worth asking about"
    NOT_APPLICABLE = "not_applicable"  # rule's not_applicable_when fired
    INSUFFICIENT_DATA = "insufficient_data"  # a required input or anchor date missing
    NOT_ASSESSED = "not_assessed"  # rule disabled, or no version in force


class Severity(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class TemporalAnchor(StrEnum):
    AGREEMENT_DATE = "agreement_date"
    ASSESSMENT_DATE = "assessment_date"
    NOTICE_DATE = "notice_date"
    BOND_PAID_DATE = "bond_paid_date"


class Era(StrEnum):
    PRE_2021 = "pre_2021"  # < 2021-03-29 : tenant / landlord
    FROM_2021 = "from_2021_03_29"  # Act v098
    FROM_2025 = "from_2025_11_25"  # Act v111


class FieldName(StrEnum):
    # The six core fields (D4). Every extraction has a value or a confident "absent" for each.
    RENT_AMOUNT = "rent_amount"  # as printed, per rent_period
    RENT_PERIOD = "rent_period"
    BOND_AMOUNT = "bond_amount"
    AGREEMENT_DATE = "agreement_date"  # date the agreement was made/signed
    START_DATE = "start_date"
    END_DATE = "end_date"  # None for periodic agreements
    # Lease facts (1.5.0, D32): values a lease term states, read so rules can check the term.
    # None = the lease does not state it. Extractions saved before 1.5.0 read them as None.
    OTHER_SECURITY_AMOUNT = "other_security_amount"  # dollars; every extra deposit, summed
    ADVANCE_RENT_AMOUNT = "advance_rent_amount"  # dollars the renter must pay in advance
    ADVANCE_RENT_PERIOD = "advance_rent_period"  # rent in advance stated as a period ("6 weeks")
    BOND_PAID_DATE = "bond_paid_date"  # date the bond was received
    BOND_LODGED_DATE = "bond_lodged_date"  # date the bond reached the RTBA
    BOND_LODGEMENT = "bond_lodgement"  # BondLodgement: what the lease says happens to the bond
    NOTICE_DATE = "notice_date"  # date a rent-increase notice was given
    INCREASE_EFFECTIVE_DATE = "increase_effective_date"  # date that increase takes effect
    INCREASE_INTERVAL = "increase_interval"  # how often the lease lets rent go up ("6 months")
    INCREASE_NOTICE = "increase_notice"  # notice the lease gives of an increase ("30 days")


# The six fields every extraction must carry (LeaseExtraction checks it).
CORE_FIELDS: Final = (
    FieldName.RENT_AMOUNT,
    FieldName.RENT_PERIOD,
    FieldName.BOND_AMOUNT,
    FieldName.AGREEMENT_DATE,
    FieldName.START_DATE,
    FieldName.END_DATE,
)


class RentPeriod(StrEnum):
    WEEK = "week"
    FORTNIGHT = "fortnight"
    CALENDAR_MONTH = "calendar_month"


class BondLodgement(StrEnum):
    """What the lease says happens to the bond. None (absent) = it says nothing either way."""

    LODGED = "lodged"  # lodged with the RTBA
    NOT_LODGED = "not_lodged"  # kept by the provider / head renter, or "will not be lodged"


class DurationUnit(StrEnum):
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    YEAR = "year"


class FieldKind(StrEnum):
    MONEY = "money"
    DATE = "date"
    ENUM = "enum"
    DURATION = "duration"  # 1.5.0: a whole number of days/weeks/months/years, "6 weeks"


FIELD_KINDS: Final = MappingProxyType(
    {
        FieldName.RENT_AMOUNT: FieldKind.MONEY,
        FieldName.RENT_PERIOD: FieldKind.ENUM,
        FieldName.BOND_AMOUNT: FieldKind.MONEY,
        FieldName.AGREEMENT_DATE: FieldKind.DATE,
        FieldName.START_DATE: FieldKind.DATE,
        FieldName.END_DATE: FieldKind.DATE,
        FieldName.OTHER_SECURITY_AMOUNT: FieldKind.MONEY,
        FieldName.ADVANCE_RENT_AMOUNT: FieldKind.MONEY,
        FieldName.ADVANCE_RENT_PERIOD: FieldKind.DURATION,
        FieldName.BOND_PAID_DATE: FieldKind.DATE,
        FieldName.BOND_LODGED_DATE: FieldKind.DATE,
        FieldName.BOND_LODGEMENT: FieldKind.ENUM,
        FieldName.NOTICE_DATE: FieldKind.DATE,
        FieldName.INCREASE_EFFECTIVE_DATE: FieldKind.DATE,
        FieldName.INCREASE_INTERVAL: FieldKind.DURATION,
        FieldName.INCREASE_NOTICE: FieldKind.DURATION,
    }
)

# The allowed values of each ENUM field.
FIELD_OPTIONS: Final[MappingProxyType[FieldName, type[StrEnum]]] = MappingProxyType(
    {FieldName.RENT_PERIOD: RentPeriod, FieldName.BOND_LODGEMENT: BondLodgement}
)

Fact = Decimal | date | str


def canonical(name: FieldName, value: str) -> str:
    """The ONE canonical string format for a field value.

    Money '620.00', date ISO 'YYYY-MM-DD', enum its value, duration '6 weeks' (see
    `canonical_duration`). Raises ValueError if unparsable.
    """
    kind = FIELD_KINDS[name]
    if kind is FieldKind.MONEY:
        return f"{to_money(value):.2f}"
    if kind is FieldKind.DATE:
        return date.fromisoformat(value).isoformat()
    if kind is FieldKind.DURATION:
        return canonical_duration(value)
    return FIELD_OPTIONS[name](value).value


def parse_fact(name: FieldName, value: str) -> Fact:
    """Parse a canonical string into the typed fact the engine consumes (Decimal dollars,
    date, the field's enum, or a duration's canonical string)."""
    kind = FIELD_KINDS[name]
    if kind is FieldKind.MONEY:
        return to_money(value)
    if kind is FieldKind.DATE:
        return date.fromisoformat(value)
    if kind is FieldKind.DURATION:
        return canonical_duration(value)
    return FIELD_OPTIONS[name](value)


def canonical_duration(value: str) -> str:
    """'6 weeks' | '6 week' | '1 month' -> '6 weeks' / '1 month'.

    A whole number >= 0, one space, a DurationUnit (plural unless the number is 1).
    Only this exact shape: free text ('six weeks', 'quarterly') is parsed in
    latch.extraction, not here.
    """
    number, unit = split_duration(value)
    return f"{number} {unit.value}" + ("" if number == 1 else "s")


def split_duration(value: str) -> tuple[int, DurationUnit]:
    """'6 weeks' -> (6, DurationUnit.WEEK). Raises ValueError if not in canonical shape."""
    parts = value.split(" ")
    if len(parts) != 2 or not parts[0].isascii() or not parts[0].isdigit():  # noqa: PLR2004
        raise ValueError(f"invalid duration: {value!r}")
    unit = parts[1].removesuffix("s")
    try:
        return int(parts[0]), DurationUnit(unit)
    except ValueError as e:
        raise ValueError(f"invalid duration: {value!r}") from e
