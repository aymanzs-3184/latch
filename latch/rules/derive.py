"""Derived facts: values we calculate from what the lease prints.

The model only copies what's printed (e.g. $2,686.67 per calendar month). Turning that
into weekly rent is arithmetic, so it happens here, in plain code.

Kept at full precision (no rounding here). Rounding weekly rent to cents and then
multiplying back by 52/12 would give a cap that differs from the lease's own monthly rent.
"""

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Final

from latch.contracts import DurationUnit, Fact, RentPeriod, split_duration

# Which lease facts each derived value is calculated from (shown in RuleResult.inputs).
DERIVED_FROM: Final = {
    "weekly_rent": ("rent_amount", "rent_period"),
    "fixed_term_over_5_years": ("start_date", "end_date"),
    "total_security": ("bond_amount", "other_security_amount"),
    "advance_rent": ("advance_rent_amount", "advance_rent_period", "rent_amount", "rent_period"),
    "increase_interval_months": ("increase_interval",),
    "increase_notice_days": ("increase_notice",),
}

# Legal assumptions baked into the conversions below (printed by worklist.py for review).
ASSUMPTIONS: Final = {
    "weekly_rent": "Calendar-month rent x 12 / 52 (a month is 52/12 weeks). "
    "Fortnightly rent / 2. Full precision, no rounding.",
    "fixed_term_over_5_years": "A fixed term from start_date to end_date, both days included, "
    "is more than 5 years when end_date is on or after the 5th anniversary of start_date "
    "(calendar years, IOLA s 44; 29 February -> 28 February). No end date (a periodic "
    "agreement) -> false. Only reg 9 of the 2019 Regulations reads it (vic.bond.maximum v2).",
    "total_security": "The bond plus every other amount the lease makes the renter pay as "
    "security (a pet deposit, key bond, amenities bond), because s 3 defines bond as any amount "
    "paid to secure the renter's performance of the agreement. No other deposit -> the bond.",
    "advance_rent": "The printed amount of rent payable in advance. When only a period is "
    "printed ('6 weeks'): weekly rent x 7ths of a week per day, x weeks, x 52/12 per month "
    "(the weekly_rent month), x 52 per year. Needs weekly_rent for a period.",
    "increase_interval_months": "The interval the lease lets rent go up at, in months: months "
    "and years exactly; days and weeks at 365 days = 12 months, so 52 weeks (364 days) is "
    "less than 12 months. 'At any time' is 0.",
    "increase_notice_days": "The notice of an increase the lease promises, in days: weeks x 7; "
    "a month is 365/12 days (so '2 months' is 60.83 days, never read as less than 60); a "
    "year 365 days.",
}

FIVE_YEARS: Final = 5
DAYS_PER_YEAR: Final = Decimal(365)
WEEKS_PER_YEAR: Final = Decimal(52)
MONTHS_PER_YEAR: Final = Decimal(12)


def derive(facts: Mapping[str, Fact]) -> dict[str, Decimal | bool]:
    """Derived facts from the gated lease facts. Each is left out when it can't be worked out,
    so a rule that needs it answers missing_input rather than guessing.

    - `weekly_rent` (dollars per week), if rent amount and period are both known.
    - `fixed_term_over_5_years` (bool), when the start date is known: false with no end date
      (periodic), else compared from the two dates.
    - `total_security` (dollars): the bond plus any other security deposits, if the bond is known.
    - `advance_rent` (dollars) the lease requires in advance, if it states an amount, or a period
      and the weekly rent is known.
    - `increase_interval_months` (months) and `increase_notice_days` (days), from the rent
      increase term the lease states.
    """
    out: dict[str, Decimal | bool] = {}
    term = _fixed_term_over_5_years(facts)
    if term is not None:
        out["fixed_term_over_5_years"] = term

    bond = facts.get("bond_amount")
    if isinstance(bond, Decimal):
        other = facts.get("other_security_amount")
        out["total_security"] = bond + (other if isinstance(other, Decimal) else Decimal(0))

    interval = facts.get("increase_interval")
    if isinstance(interval, str):
        out["increase_interval_months"] = _months(interval)
    notice = facts.get("increase_notice")
    if isinstance(notice, str):
        out["increase_notice_days"] = _days(notice)

    weekly = _weekly_rent(facts)
    if weekly is not None:
        out["weekly_rent"] = weekly

    advance = facts.get("advance_rent_amount")
    period = facts.get("advance_rent_period")
    if isinstance(advance, Decimal):
        out["advance_rent"] = advance
    elif isinstance(period, str) and weekly is not None:
        out["advance_rent"] = _rent_for(period, weekly)
    return out


def _weekly_rent(facts: Mapping[str, Fact]) -> Decimal | None:
    amount = facts.get("rent_amount")
    period = facts.get("rent_period")
    if not isinstance(amount, Decimal) or not isinstance(period, str):
        return None
    match RentPeriod(period):
        case RentPeriod.WEEK:
            return amount
        case RentPeriod.FORTNIGHT:
            return amount / 2
        case RentPeriod.CALENDAR_MONTH:
            # Legal assumption (listed for legal review): a month is 52/12 weeks.
            return amount * 12 / 52


def _months(duration: str) -> Decimal:
    """'6 months' -> 6; '1 year' -> 12; '52 weeks' -> 11.96...; '0 days' -> 0."""
    number, unit = split_duration(duration)
    n = Decimal(number)
    match unit:
        case DurationUnit.MONTH:
            return n
        case DurationUnit.YEAR:
            return n * MONTHS_PER_YEAR
        case DurationUnit.WEEK:
            return n * 7 * MONTHS_PER_YEAR / DAYS_PER_YEAR
        case DurationUnit.DAY:
            return n * MONTHS_PER_YEAR / DAYS_PER_YEAR


def _days(duration: str) -> Decimal:
    """'30 days' -> 30; '2 weeks' -> 14; '2 months' -> 60.83...; '1 year' -> 365."""
    number, unit = split_duration(duration)
    n = Decimal(number)
    match unit:
        case DurationUnit.DAY:
            return n
        case DurationUnit.WEEK:
            return n * 7
        case DurationUnit.MONTH:
            return n * DAYS_PER_YEAR / MONTHS_PER_YEAR
        case DurationUnit.YEAR:
            return n * DAYS_PER_YEAR


def _rent_for(duration: str, weekly: Decimal) -> Decimal:
    """Rent for a period, from weekly rent: '6 weeks' at $550 -> $3,300."""
    number, unit = split_duration(duration)
    n = Decimal(number)
    match unit:
        case DurationUnit.DAY:
            return weekly / 7 * n
        case DurationUnit.WEEK:
            return weekly * n
        case DurationUnit.MONTH:
            return weekly * WEEKS_PER_YEAR / MONTHS_PER_YEAR * n
        case DurationUnit.YEAR:
            return weekly * WEEKS_PER_YEAR * n


def _fixed_term_over_5_years(facts: Mapping[str, Fact]) -> bool | None:
    start = facts.get("start_date")
    end = facts.get("end_date")
    if not isinstance(start, date):
        return None  # no dates to go on (an end date alone: a fixed term of unknown length)
    if not isinstance(end, date):
        return False  # a start and no end: a periodic agreement, not a fixed term
    return end >= _anniversary(start, FIVE_YEARS)


def _anniversary(start: date, years: int) -> date:
    """The same day `years` later; 29 February becomes 28 February in a common year."""
    try:
        return start.replace(year=start.year + years)
    except ValueError:
        return start.replace(year=start.year + years, day=28)
