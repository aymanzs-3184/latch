"""Classifier labels -> REVIEW flags ("worth asking about").

The classifier can only ever raise REVIEW. Only rules can produce BREACH, and the
Flag contract rejects a classifier flag that tries.
"""

from collections.abc import Sequence
from typing import Final

from latch.contracts import ClauseCategory, ClauseLabel, ConcernCode, Flag, Outcome, Risk, Severity

from .messages import review_message_key

# Categories that touch money get MEDIUM; everything else is LOW.
REVIEW_SEVERITY: Final = {
    ClauseCategory.BOND: Severity.MEDIUM,
    ClauseCategory.FEES: Severity.MEDIUM,
    ClauseCategory.RENT_INCREASE: Severity.MEDIUM,
}

# With a concern, its severity replaces the category's. It only orders the report (most
# serious first); every one of these is still REVIEW, never a breach.
# HIGH: the term takes away a protection the renter cannot get back later (their home, their
# deposit, their right to complain). MEDIUM: money or the renter's duties. LOW: house rules.
CONCERN_SEVERITY: Final = {
    ConcernCode.LOCKOUT: Severity.HIGH,
    ConcernCode.RIGHTS_WAIVER: Severity.HIGH,
    ConcernCode.BOND_NON_REFUNDABLE: Severity.HIGH,
    ConcernCode.ENTRY_WITHOUT_NOTICE: Severity.HIGH,
    ConcernCode.DISCRIMINATION: Severity.HIGH,
    ConcernCode.ADVANCE_RENT: Severity.MEDIUM,
    ConcernCode.EXTRA_SECURITY: Severity.MEDIUM,
    ConcernCode.BOND_HOLDBACK: Severity.MEDIUM,
    ConcernCode.PAYMENT_METHOD_FEE: Severity.MEDIUM,
    ConcernCode.LATE_FEE_PENALTY: Severity.MEDIUM,
    ConcernCode.TRIBUNAL_COSTS: Severity.MEDIUM,
    ConcernCode.COMPULSORY_INSURANCE: Severity.MEDIUM,
    ConcernCode.EXIT_CLEANING: Severity.MEDIUM,
    ConcernCode.WEAR_CHARGE: Severity.MEDIUM,
    ConcernCode.UTILITY_CHARGE: Severity.MEDIUM,
    ConcernCode.PET_DEPOSIT: Severity.MEDIUM,
    ConcernCode.REPAIR_SHIFT: Severity.MEDIUM,
    ConcernCode.SURVEILLANCE_PRIVACY: Severity.MEDIUM,
    ConcernCode.TERMINATION_RESTRICTION: Severity.MEDIUM,
    ConcernCode.RENT_INCREASE_TERM: Severity.MEDIUM,
    ConcernCode.INSPECTION_FREQUENCY: Severity.LOW,
    ConcernCode.GOVERNING_LAW: Severity.LOW,
    ConcernCode.PET_REFUSAL: Severity.LOW,
    ConcernCode.OCCUPANT_RESTRICTION: Severity.LOW,
}


def flags_from_labels(labels: Sequence[ClauseLabel]) -> list[Flag]:
    """One REVIEW flag per clause labelled risk=review, sorted by clause id."""
    flags = []
    for label in sorted(labels, key=lambda lb: lb.clause_id):
        if label.risk is not Risk.REVIEW:
            continue
        params = {"category": label.category.value}
        if label.concern is not None:
            severity = CONCERN_SEVERITY[label.concern]
            params["concern"] = label.concern.value
        else:
            severity = REVIEW_SEVERITY.get(label.category, Severity.LOW)
        flags.append(
            Flag(
                flag_id=f"clause:{label.clause_id}",
                origin="classifier",
                outcome=Outcome.REVIEW,
                severity=severity,
                clause_id=label.clause_id,
                message_key=review_message_key(label),
                params=params,
            )
        )
    return flags
