"""Property tests: things that hold for ANY lease, checked on random ones (hypothesis).

Run against the hand-written test pack, in evaluation mode unless a test says otherwise
(the test pack is all disabled, so production mode would hide every outcome).
"""

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from hypothesis import given, settings
from hypothesis import strategies as st

from latch.contracts import Determination, Fact, Mode, Outcome, RentPeriod, RuleId, Timeline
from latch.rules.engine import Engine
from latch.rules.loader import load_pack

PACK_DIR = Path(__file__).parent / "fixtures" / "pack"
PACK = load_pack(PACK_DIR, env="test")
ENGINE = Engine(PACK)
DOC = UUID("00000000-0000-0000-0000-000000000001")
BOND = RuleId("vic.bond.maximum")

# --- Strategies -------------------------------------------------------------------------

money = st.decimals(min_value=0, max_value=20_000, places=2, allow_nan=False, allow_infinity=False)
days = st.dates(min_value=date(2019, 1, 1), max_value=date(2028, 12, 31))
periods = st.sampled_from([p.value for p in RentPeriod])


def maybe(strategy: st.SearchStrategy[Any]) -> st.SearchStrategy[Any]:
    """The value, or None (meaning: leave it out)."""
    return st.none() | strategy


@st.composite
def leases(draw: st.DrawFn) -> tuple[dict[str, Fact], Timeline]:
    """Random facts and timeline, where any optional piece may be missing."""
    agreement = draw(days)
    facts = {
        "rent_amount": draw(maybe(money)),
        "rent_period": draw(maybe(periods)),
        "bond_amount": draw(maybe(money)),
        "agreement_date": agreement,
        "start_date": draw(maybe(days)),
    }
    timeline: dict[str, Any] = {
        "agreement_date": agreement,
        "assessment_date": agreement + timedelta(days=draw(st.integers(0, 3000))),
        "notice_date": draw(maybe(days)),
        "bond_paid_date": draw(maybe(days)),
        "increase_effective_date": draw(maybe(days)),
        "bond_lodged_date": draw(maybe(days)),
    }
    # Only the fields this contract version has (bond_lodged_date arrives in 1.1.0).
    timeline = {k: v for k, v in timeline.items() if k in Timeline.model_fields}
    return (
        {k: v for k, v in facts.items() if v is not None},
        Timeline.model_validate({k: v for k, v in timeline.items() if v is not None}),
    )


def run(facts: dict[str, Fact], timeline: Timeline, mode: Mode = "evaluation") -> Determination:
    return ENGINE.determine(DOC, facts, timeline, [], mode=mode)


def bond_outcome(facts: dict[str, Fact], timeline: Timeline) -> Outcome:
    (r,) = [r for r in run(facts, timeline).results if r.rule_id == BOND]
    return r.outcome


# --- Properties -------------------------------------------------------------------------


@settings(max_examples=300, deadline=None)
@given(leases(), st.sampled_from(["production", "evaluation"]))
def test_never_raises_and_is_deterministic(lease, mode):
    facts, timeline = lease
    first = run(facts, timeline, mode)
    assert first.model_dump_json() == run(facts, timeline, mode).model_dump_json()
    assert len(first.results) == len(PACK.rules)  # one result per rule, always


@settings(max_examples=300, deadline=None)
@given(leases())
def test_production_never_flags_a_disabled_rule(lease):
    facts, timeline = lease
    d = run(facts, timeline, mode="production")
    disabled = {r.rule_id for r in d.results if not r.enabled}
    assert not [f for f in d.flags if f.rule_id in disabled]


@settings(max_examples=300, deadline=None)
@given(leases())
def test_breach_only_with_every_input_present(lease):
    """A rule with a missing anchor or input can't say BREACH."""
    facts, timeline = lease
    for r in run(facts, timeline).results:
        if r.reason_code.startswith(("missing_input:", "missing_anchor:")):
            assert r.outcome is Outcome.INSUFFICIENT_DATA


@settings(max_examples=300, deadline=None)
@given(
    rent=money,
    period=periods,
    bond=money,
    extra=st.decimals(min_value="0.01", max_value=5_000, places=2),
    agreement=st.dates(min_value=date(2021, 3, 29), max_value=date(2028, 12, 31)),
)
def test_bond_breach_is_monotonic(rent, period, bond, extra, agreement):
    """If a bond breaches, any bigger bond on the same lease breaches too."""
    timeline = Timeline(agreement_date=agreement, assessment_date=agreement)
    lease = {"rent_amount": rent, "rent_period": period, "agreement_date": agreement}
    if bond_outcome({**lease, "bond_amount": bond}, timeline) is Outcome.BREACH:
        bigger = bond + Decimal(extra)
        assert bond_outcome({**lease, "bond_amount": bigger}, timeline) is Outcome.BREACH


@settings(max_examples=200, deadline=None)
@given(lease=leases(), drop=st.sampled_from(["bond_amount", "rent_amount", "rent_period"]))
def test_dropping_a_bond_input_never_breaches(lease, drop):
    facts, timeline = lease
    facts.pop(drop, None)
    assert bond_outcome(facts, timeline) is not Outcome.BREACH
