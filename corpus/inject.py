"""Add the deliberate parts of a case: one rule breach, extra clauses, fake PII.

docs/plans/corpus.md "Injection". Every injection is recorded, so the manifest says exactly
what was put into each lease.

Names come from short built-in lists rather than Faker: Faker's output changes between
versions, which would change the PDFs' bytes, and the corpus must regenerate identically.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Final

import yaml

from corpus.oracle import Oracle
from corpus.sample import CaseSpec, add_months, business_days_after, monthly_cap
from corpus.schema import ManifestClause
from latch.contracts import ClauseCategory, Outcome, Risk
from latch.legal.eras import to_era

BANK_PATH: Final = Path(__file__).resolve().parent / "clause_bank" / "bank.yaml"

FIRST_NAMES: Final = (
    "Amelia", "Bao", "Callum", "Deepa", "Elias", "Farah", "Gus", "Hana", "Ivan", "Jasmin",
    "Kai", "Lena", "Marco", "Nadia", "Oscar", "Pooja", "Quinn", "Rhys", "Sana", "Tomas",
    "Uma", "Vinh", "Wren", "Xavier", "Yara", "Zane", "Asha", "Bruno", "Cleo", "Dev",
)  # fmt: skip
LAST_NAMES: Final = (
    "Abbott", "Barlow", "Castillo", "Dang", "Ellison", "Fong", "Garrett", "Hoang", "Iyer",
    "Jovanovic", "Kowalski", "Lambert", "Moretti", "Nakamura", "Okafor", "Pham", "Quigley",
    "Rossi", "Sharma", "Takahashi", "Underwood", "Varga", "Whitlock", "Xu", "Yilmaz", "Zhou",
)  # fmt: skip
AGENCIES: Final = ("Harbour Lane Realty", "Northside Property Co", "Elm & Oak Rentals")
STREETS: Final = ("Albert St", "Banksia Ave", "Cole Rd", "Dorset Pde", "Elgin Ct", "Fern Gr")
SUBURBS: Final = (
    ("Clayton", "3168"), ("Carlton", "3053"), ("Footscray", "3011"),
    ("Box Hill", "3128"), ("Brunswick", "3056"), ("Caulfield", "3162"),
)  # fmt: skip

BREACH_RATE: Final = 0.35
AGENT_RATE: Final = 0.6
DOB_RATE: Final = 0.10
PASSPORT_RATE: Final = 0.05
RISKY_CLAUSE_RATE: Final = 0.30


@dataclass
class Person:
    name: str
    email: str
    phone: str


@dataclass
class Parties:
    """Who is named in the lease, plus every PII string as printed."""

    provider: Person
    renters: list[Person]
    agent: Person | None
    agency: str | None
    premises: str
    dob: str | None = None
    passport: str | None = None
    pii: list[str] = field(default_factory=list)


# ---- PII --------------------------------------------------------------------------------


def _person(rng: random.Random, domain: str) -> Person:
    first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
    email = f"{first.lower()}.{last.lower()}{rng.randint(1, 99)}@{domain}"
    phone = f"04{rng.randint(10, 99)} {rng.randint(100, 999)} {rng.randint(100, 999)}"
    return Person(name=f"{first} {last}", email=email, phone=phone)


def inject_pii(rng: random.Random) -> Parties:
    """Fake parties; 10% of renters get a date of birth line, 5% a passport number."""
    provider = _person(rng, "example.com")
    renters = [_person(rng, "example.net") for _ in range(rng.choice((1, 1, 2)))]
    agent = _person(rng, "example.org") if rng.random() < AGENT_RATE else None
    agency = rng.choice(AGENCIES) if agent else None
    suburb, postcode = rng.choice(SUBURBS)
    premises = f"{rng.randint(1, 240)} {rng.choice(STREETS)}, {suburb} VIC {postcode}"
    parties = Parties(provider, renters, agent, agency, premises)

    if rng.random() < DOB_RATE:
        born = date(1980, 1, 1) + timedelta(days=rng.randint(0, 9000))
        parties.dob = born.strftime("%d/%m/%Y")
    if rng.random() < PASSPORT_RATE:
        parties.passport = f"P{rng.choice('ABCDEFGHJKLMN')}{rng.randint(1000000, 9999999)}"

    # Every string a redactor must remove, in the order it appears.
    for person in [provider, *([agent] if agent else []), *renters]:
        parties.pii += [person.name, person.email, person.phone]
    if parties.dob:
        parties.pii.append(parties.dob)
    if parties.passport:
        parties.pii.append(parties.passport)
    return parties


# ---- clauses ----------------------------------------------------------------------------


def load_bank(path: Path = BANK_PATH) -> list[dict[str, str]]:
    """The clause bank as a list of {id, category, risk, text}."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return list(data["clauses"])


def inject_clauses(
    spec: CaseSpec, bank: list[dict[str, str]], rng: random.Random
) -> list[ManifestClause]:
    """2-6 additional terms, ~30% of them risky, in the lease's era vocabulary."""
    risky = [c for c in bank if c["risk"] == "review"]
    plain = [c for c in bank if c["risk"] == "ok"]
    chosen: list[dict[str, str]] = []
    for _ in range(rng.randint(2, 6)):
        pool = risky if rng.random() < RISKY_CLAUSE_RATE else plain
        options = [c for c in pool if c not in chosen]
        if options:
            chosen.append(rng.choice(options))
    return [
        ManifestClause(
            ordinal=i,
            text=to_era(c["text"], spec.era),
            category=ClauseCategory(c["category"]),
            risk=Risk(c["risk"]),
            bank_id=c["id"],
        )
        for i, c in enumerate(chosen)
    ]


# ---- rule breaches ----------------------------------------------------------------------


def _breach_bond_maximum(spec: CaseSpec, oracle: Oracle, rng: random.Random) -> None:
    tolerance = oracle.value("vic.bond.maximum", "tolerance", spec.agreement_date)
    if tolerance is None:
        return
    over = Decimal(rng.randint(1, 600))
    spec.bond_amount = monthly_cap(spec.rent_amount, spec.rent_period) + tolerance + over


def _breach_bond_lodgement(spec: CaseSpec, oracle: Oracle, rng: random.Random) -> None:
    paid = spec.timeline.bond_paid_date
    if paid is None:
        return
    days = oracle.value("vic.bond.lodgement", "lodge_within_business_days", paid)
    if days is None:
        return
    late = business_days_after(paid, int(days) + rng.randint(1, 10))
    spec.timeline = spec.timeline.model_copy(update={"bond_lodged_date": late})


def _breach_notice_period(spec: CaseSpec, oracle: Oracle, rng: random.Random) -> None:
    increase = spec.timeline.increase_effective_date
    notice = spec.timeline.notice_date
    if increase is None or notice is None:
        return
    minimum = oracle.value("vic.rent_increase.notice_period", "min_notice_days", notice)
    if minimum is None:
        return
    short = int(minimum) - rng.randint(1, 30)
    spec.timeline = spec.timeline.model_copy(
        update={"notice_date": increase - timedelta(days=short)}
    )


def _breach_frequency(spec: CaseSpec, oracle: Oracle, rng: random.Random) -> None:
    notice = spec.timeline.notice_date
    if notice is None:
        return
    months = oracle.value("vic.rent_increase.frequency", "min_months_between", notice)
    if months is None:
        return
    # Increase a little before the earliest allowed date, still with long notice.
    increase = add_months(spec.start_date, int(months)) - timedelta(days=rng.randint(1, 60))
    spec.timeline = spec.timeline.model_copy(
        update={
            "increase_effective_date": increase,
            "notice_date": increase - timedelta(days=rng.randint(95, 120)),
        }
    )


BREACHES: Final = {
    "vic.bond.maximum": _breach_bond_maximum,
    "vic.bond.lodgement": _breach_bond_lodgement,
    "vic.rent_increase.notice_period": _breach_notice_period,
    "vic.rent_increase.frequency": _breach_frequency,
}


def inject_rule_breach(spec: CaseSpec, oracle: Oracle, rng: random.Random) -> None:
    """With probability BREACH_RATE, make the lease breach exactly one rule.

    A mutation is kept only if the oracle then sees a breach of that rule and of no other,
    so recall stays attributable. Otherwise the next rule is tried; if none works the case
    stays compliant.
    """
    if rng.random() >= BREACH_RATE:
        return
    # A lease that already breaches exactly one rule is that rule's breach case as drawn: a
    # notice inside the COVID-19 window (s 539, a rule with no mutation of its own) breaches
    # whatever else is done, so every injected breach would be rejected and the last attempt
    # would move the notice out of the window, losing the corpus's only s 539 case (syn-000049).
    # Recorded like an injected breach (so every expected breach stays attributable), marked
    # as drawn: nothing was mutated.
    already = [r for r, e in oracle.expected(spec).items() if e.outcome is Outcome.BREACH]
    if len(already) == 1:
        spec.injected.append({"kind": "rule_breach", "rule_id": already[0], "how": "as_drawn"})
        return
    rule_ids = list(BREACHES)
    rng.shuffle(rule_ids)
    for rule_id in rule_ids:
        before = (spec.bond_amount, spec.timeline)
        BREACHES[rule_id](spec, oracle, rng)
        expected = oracle.expected(spec)
        breached = [r for r, e in expected.items() if e.outcome is Outcome.BREACH]
        if breached == [rule_id]:
            spec.injected.append({"kind": "rule_breach", "rule_id": rule_id})
            return
        spec.bond_amount, spec.timeline = before  # undo and try the next rule
