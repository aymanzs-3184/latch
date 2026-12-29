"""Segmented clauses and their classifier labels."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .extraction import BBox
from .types import ClauseId


class ClauseCategory(StrEnum):
    BOND = "bond"
    RENT_INCREASE = "rent_increase"
    REPAIRS = "repairs"
    ENTRY = "entry"
    FEES = "fees"
    BREAK_LEASE = "break_lease"
    OTHER = "other"


class Risk(StrEnum):
    OK = "ok"
    REVIEW = "review"


class ConcernCode(StrEnum):
    """Why a `review` clause is worth asking about: a closed list, one report text each.

    Still a sensor label, like `Risk`: it names what the clause does, never whether that is
    lawful. Contract 1.4.0 (D30). Started from bundle 1's `issue_catalog` in the external
    synthetic test set.
    """

    # money
    ADVANCE_RENT = "advance_rent"  # more than the usual rent up front
    EXTRA_SECURITY = "extra_security"  # a deposit or "bond" on top of the bond
    BOND_NON_REFUNDABLE = "bond_non_refundable"
    BOND_HOLDBACK = "bond_holdback"  # bond kept back or deducted by default
    PAYMENT_METHOD_FEE = "payment_method_fee"  # a fee to pay rent, or one payment method only
    LATE_FEE_PENALTY = "late_fee_penalty"
    TRIBUNAL_COSTS = "tribunal_costs"  # the renter pays the provider's legal or tribunal costs
    COMPULSORY_INSURANCE = "compulsory_insurance"
    EXIT_CLEANING = "exit_cleaning"  # professional cleaning or fumigation at the end
    WEAR_CHARGE = "wear_charge"  # charges for fair wear and tear
    UTILITY_CHARGE = "utility_charge"  # the provider's costs (insurance, rates, call-outs)
    PET_DEPOSIT = "pet_deposit"
    # repairs and access
    REPAIR_SHIFT = "repair_shift"  # the provider's repair or upkeep duties moved to the renter
    ENTRY_WITHOUT_NOTICE = "entry_without_notice"
    INSPECTION_FREQUENCY = "inspection_frequency"
    SURVEILLANCE_PRIVACY = "surveillance_privacy"
    LOCKOUT = "lockout"  # locks changed or the renter removed without an order
    # rights and ending
    RIGHTS_WAIVER = "rights_waiver"  # giving up VCAT, CAV, complaints or other rights
    TERMINATION_RESTRICTION = "termination_restriction"
    RENT_INCREASE_TERM = "rent_increase_term"  # an increase schedule or notice set in the lease
    GOVERNING_LAW = "governing_law"  # another state's or country's law or forum
    # living there
    PET_REFUSAL = "pet_refusal"
    OCCUPANT_RESTRICTION = "occupant_restriction"  # guests, curfews, children, absences
    DISCRIMINATION = "discrimination"


class Clause(BaseModel):
    model_config = ConfigDict(frozen=True)
    clause_id: ClauseId
    document_id: UUID
    ordinal: int = Field(ge=0)
    text: str  # REDACTED text
    page: int | None = None
    bbox: BBox | None = None
    item_ref: str | None = None  # Form 1 item, e.g. "7" or "additional-3"
    section: Literal["standard", "additional_terms", "unknown"] = "unknown"


class ClauseLabel(BaseModel):
    model_config = ConfigDict(frozen=True)
    clause_id: ClauseId
    category: ClauseCategory
    risk: Risk
    category_scores: dict[ClauseCategory, float]  # softmax, sums to ~1
    risk_score: float = Field(ge=0, le=1)  # P(review)
    model_id: str  # e.g. "deberta-v3-small@<sha12>"
    # Only on a `review` label, and only from classifiers that give one (llm); None means
    # "no specific concern", and the report falls back to the category's text.
    concern: ConcernCode | None = None

    @model_validator(mode="after")
    def _concern_only_on_review(self) -> ClauseLabel:
        if self.concern is not None and self.risk is not Risk.REVIEW:
            raise ValueError("a concern is only given for a clause labelled review")
        return self
