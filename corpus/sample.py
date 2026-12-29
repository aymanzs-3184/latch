"""Draw one synthetic lease (a CaseSpec) from a seed. docs/plans/corpus.md "Sampling".

Every case has its own `random.Random`, seeded from (root seed, case number), so any one
case can be regenerated alone and the same seed always gives the same lease.

The sampler only draws *compliant* leases (bond within the cap or its tolerance band,
long notice, lodgement on time, increases a year apart). Breaches are added afterwards by
`inject.py`, one per case at most, so every breach in the corpus is deliberate and recorded.
"""

from __future__ import annotations

import calendar
import math
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

import holidays

from latch.contracts import Era, TimelineInput
from latch.legal.eras import era_for

CENT = Decimal("0.01")

# The corpus covers agreements made in this window.
FIRST_DAY = date(2016, 1, 1)
LAST_DAY = date(2026, 9, 30)

# Era weights (plan) and the date range each era covers inside the window.
ERA_WEIGHTS = {Era.PRE_2021: 0.3, Era.FROM_2021: 0.5, Era.FROM_2025: 0.2}
ERA_RANGES = {
    Era.PRE_2021: (FIRST_DAY, date(2021, 3, 28)),
    Era.FROM_2021: (date(2021, 3, 29), date(2025, 11, 24)),
    Era.FROM_2025: (date(2025, 11, 25), LAST_DAY),
}
# Dates where the law changed; 15% of agreements land within 7 days of one.
BOUNDARIES = (date(2021, 3, 29), date(2024, 7, 1), date(2025, 11, 25))

PERIOD_WEIGHTS = {"week": 0.55, "calendar_month": 0.40, "fortnight": 0.05}
TERMS_MONTHS = (6, 12, 24, None)  # None = periodic agreement

# How often each optional feature appears (plan "Sampling").
NEAR_BOUNDARY_RATE = 0.15
HIGH_RENT_RATE = 0.10
TOLERANCE_BAND_RATE = 0.10
WHOLE_DOLLAR_BOND_RATE = 0.20
RENT_INCREASE_RATE = 0.40
BOND_DATES_RATE = 0.40
SATURDAY = 5

VIC_HOLIDAYS = holidays.country_holidays("AU", subdiv="VIC")  # pinned in pyproject.toml


@dataclass
class CaseSpec:
    """One lease, before rendering. Money is Decimal dollars; dates are `date`."""

    base_id: str
    seed: int
    era: Era
    agreement_date: date
    start_date: date
    end_date: date | None
    rent_period: str  # week | fortnight | calendar_month
    rent_amount: Decimal  # as printed, per rent_period
    bond_amount: Decimal
    timeline: TimelineInput
    injected: list[dict[str, str]] = field(default_factory=list)


def rng_for(root_seed: int, index: int) -> random.Random:
    """The case's own generator. String seeds hash the same on every run and platform."""
    return random.Random(f"latch-corpus:{root_seed}:{index}")  # noqa: S311 — test data, not security


def add_months(d: date, months: int) -> date:
    """Same day `months` later, clamped to the end of a short month."""
    total = d.month - 1 + months
    year, month = d.year + total // 12, total % 12 + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def business_days_after(d: date, n: int) -> date:
    """The n-th Victorian business day after `d`."""
    day = d
    while n > 0:
        day += timedelta(days=1)
        if day.weekday() < SATURDAY and day not in VIC_HOLIDAYS:
            n -= 1
    return day


def monthly_cap(rent_amount: Decimal, rent_period: str) -> Decimal:
    """One month's rent in dollars, worked out from the printed amount (weekly x 52 / 12)."""
    if rent_period == "calendar_month":
        return rent_amount
    weekly = rent_amount if rent_period == "week" else rent_amount / 2
    return (weekly * 52 / 12).quantize(CENT, rounding=ROUND_HALF_UP)


def _pick[K](rng: random.Random, weights: dict[K, float]) -> K:
    """One key, drawn with the given weights."""
    return rng.choices(list(weights), weights=list(weights.values()))[0]


def _uniform_date(rng: random.Random, first: date, last: date) -> date:
    return first + timedelta(days=rng.randint(0, (last - first).days))


def _agreement_date(rng: random.Random) -> date:
    """15% near a boundary (where effective-dating bugs live), otherwise by era weight."""
    if rng.random() < NEAR_BOUNDARY_RATE:
        boundary = rng.choice(BOUNDARIES)
        return boundary + timedelta(days=rng.randint(-7, 7))
    era = _pick(rng, ERA_WEIGHTS)
    first, last = ERA_RANGES[era]
    return _uniform_date(rng, first, last)


def _weekly_rent(rng: random.Random) -> Decimal:
    """Whole-dollar weekly rent: log-normal around $520, 10% above the $900 threshold."""
    if rng.random() < HIGH_RENT_RATE:
        return Decimal(rng.randint(905, 1500))
    value = math.exp(rng.gauss(math.log(520), 0.35))
    return Decimal(round(min(max(value, 250), 1500)))


def _printed_rent(weekly: Decimal, period: str) -> Decimal:
    """What the lease prints, rounded to cents as a person would."""
    if period == "week":
        return weekly
    if period == "fortnight":
        return weekly * 2
    return (weekly * 52 / 12).quantize(CENT, rounding=ROUND_HALF_UP)


def _bond(rng: random.Random, cap: Decimal) -> Decimal:
    """Usually exactly one month's rent; 10% just over it, inside the $10 tolerance band."""
    roll = rng.random()
    if roll < TOLERANCE_BAND_RATE:
        return cap + Decimal(rng.randint(1, 1000)) / 100
    if roll < TOLERANCE_BAND_RATE + WHOLE_DOLLAR_BOND_RATE:
        return cap.quantize(Decimal(1), rounding=ROUND_DOWN)
    return cap


def _timeline(rng: random.Random, start: date) -> TimelineInput:
    """~40% have a rent-increase notice, ~40% bond dates. All of them compliant."""
    notice_date = increase_date = paid = lodged = None
    if rng.random() < RENT_INCREASE_RATE:
        increase_date = add_months(start, 12) + timedelta(days=rng.randint(0, 120))
        notice_date = increase_date - timedelta(days=rng.randint(95, 120))
    if rng.random() < BOND_DATES_RATE:
        paid = start - timedelta(days=rng.randint(0, 7))
        lodged = business_days_after(paid, rng.randint(1, 10))
    return TimelineInput(
        notice_date=notice_date,
        increase_effective_date=increase_date,
        bond_paid_date=paid,
        bond_lodged_date=lodged,
    )


def draw(root_seed: int, index: int) -> CaseSpec:
    """Case number `index` of the corpus seeded with `root_seed`."""
    rng = rng_for(root_seed, index)
    agreement = _agreement_date(rng)
    start = agreement + timedelta(days=rng.randint(0, 30))
    term = rng.choice(TERMS_MONTHS)
    end = add_months(start, term) - timedelta(days=1) if term else None

    period = _pick(rng, PERIOD_WEIGHTS)
    rent = _printed_rent(_weekly_rent(rng), period)
    bond = _bond(rng, monthly_cap(rent, period))

    return CaseSpec(
        base_id=f"syn-{index:06d}",
        seed=root_seed,
        era=era_for(agreement),
        agreement_date=agreement,
        start_date=start,
        end_date=end,
        rent_period=period,
        rent_amount=rent,
        bond_amount=bond,
        timeline=_timeline(rng, start),
    )
