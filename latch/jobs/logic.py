"""PURE helpers shared with the evaluation harness, so it cannot drift from production.

Both `stages.gate` and `latch/evaluation/runner.py` call these.
"""

from collections.abc import Mapping
from datetime import date
from typing import Final

from latch.contracts import Fact, FieldName, LeaseExtraction, Timeline, TimelineInput

REQUIRED_NON_NULL: Final = frozenset({FieldName.AGREEMENT_DATE})


def gate_fields(x: LeaseExtraction, threshold: float) -> list[FieldName]:
    """Fields the student must confirm (FieldName declaration order).

    Below-threshold model fields, plus required fields the model says are absent — the
    timeline cannot be built without agreement_date, so a confident "absent" still asks.
    """
    below = set(x.below(threshold))
    below |= {
        n for n in REQUIRED_NON_NULL if x.fields[n].value is None and x.fields[n].source == "model"
    }
    return [n for n in FieldName if n in below]


def build_timeline(
    x: LeaseExtraction, threshold: float, t: TimelineInput, assessment_date: date
) -> Timeline:
    """Timeline from gated facts + the student's dates. assessment_date is fixed per job.

    A date the student typed wins; otherwise a date the lease itself prints (and that passed
    the gate) is used, so a lease that records its bond and notice dates needs no typing.
    """
    facts = x.facts(threshold)
    agreement = facts["agreement_date"]
    if not isinstance(agreement, date):
        raise TypeError("agreement_date fact is not a date")
    return Timeline(
        agreement_date=agreement,
        assessment_date=assessment_date,
        notice_date=t.notice_date or _date(facts, FieldName.NOTICE_DATE),
        bond_paid_date=t.bond_paid_date or _date(facts, FieldName.BOND_PAID_DATE),
        increase_effective_date=(
            t.increase_effective_date or _date(facts, FieldName.INCREASE_EFFECTIVE_DATE)
        ),
        bond_lodged_date=t.bond_lodged_date or _date(facts, FieldName.BOND_LODGED_DATE),
    )


def _date(facts: Mapping[str, Fact], name: FieldName) -> date | None:
    value = facts.get(name.value)
    return value if isinstance(value, date) else None
