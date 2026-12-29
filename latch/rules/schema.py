"""RuleSpec: the shape of one rule YAML file (latch/rules/pack/<id>.v<version>.yaml).

Every model uses extra="forbid", so a typo in a YAML key is an error, not silently ignored.
"""

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from latch.contracts import RuleId, Severity, TemporalAnchor

from .constants import PENDING_LEGAL_REVIEW

# How far a legal value has been checked, weakest first.
#   PENDING_LEGAL_REVIEW: nobody (and no machine check) has confirmed it
#   machine_verified: rulegen's automatic checks all passed (rule_authoring.md section 4)
#   certified: a lawyer signed it off
Status = Literal["PENDING_LEGAL_REVIEW", "machine_verified", "certified"]

# The same scale as contracts.Citation.verification uses.
Verification = Literal["pending", "machine_verified", "certified"]
_VERIFICATION: dict[str, Verification] = {
    PENDING_LEGAL_REVIEW: "pending",
    "machine_verified": "machine_verified",
    "certified": "certified",
}
_STRENGTH: dict[Verification, int] = {"pending": 0, "machine_verified": 1, "certified": 2}


def _check_decimal(v: str) -> str:
    """Numbers are written as strings in YAML ("900.00") so they never pass through float."""
    try:
        Decimal(v)
    except InvalidOperation as e:
        raise ValueError(f"not a decimal string: {v!r}") from e
    return v


class SourceRef(BaseModel):
    """One version of one provision, e.g. reg 17 of the 2021 Regulations, version 1.

    section_id may be "*" when it means a whole instrument version (a rule's boundary).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")
    act_id: str  # rta1997vic | rtr2021vic | iola1984vic ...
    section_id: str
    version_no: int


class LegalValue(BaseModel):
    """A number that comes from the law, how well it's been checked, and where it came from."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    value: str
    status: Status
    source: SourceRef | None = None

    @field_validator("value")
    @classmethod
    def _decimal(cls, v: str) -> str:
        return _check_decimal(v)

    @model_validator(mode="after")
    def _checked_values_say_where_from(self) -> "LegalValue":
        # A value can't be verified without pointing at the text it was verified against.
        if self.status != PENDING_LEGAL_REVIEW and self.source is None:
            raise ValueError(f"a {self.status} value needs a source")
        return self


class CitationSpec(BaseModel):
    """The provision the rule is based on, e.g. rta1997vic s31 or rtr2021vic reg 17."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    act_id: str = "rta1997vic"
    section_id: str
    status: Status


class RuleInputs(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    required: list[str] = []  # facts from the lease, e.g. bond_amount
    derived: list[str] = []  # computed by derive.py, e.g. weekly_rent
    # The lease term the rule checks, e.g. increase_interval. When the lease states none of
    # these the rule does not apply (NOT_APPLICABLE / "not_stated"): there is no term to check.
    stated: list[str] = []
    # Facts shown to the report when the lease has them, never needed: e.g. other_security_amount
    # next to the bond. Params only; an expression can't use them (they may be absent).
    optional: list[str] = []


class RuleSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # Identity and which dates this version covers
    id: RuleId = Field(pattern=r"^vic\.[a-z_]+(\.[a-z_]+)+$")
    version: int = Field(ge=1)
    effective_from: date
    effective_to: date | None  # EXCLUSIVE; None = still in force
    act_version: int  # RTA version in force at effective_from
    boundary: SourceRef | None = None  # the instrument version whose change opened this version
    temporal_anchor: TemporalAnchor  # which timeline date picks the version

    # What the rule reads
    inputs: RuleInputs
    constants: dict[str, LegalValue] = {}

    # What the rule computes (expressions, evaluated by expr.py)
    not_applicable_when: str | None = None
    # True when the lease's six fields cannot settle the answer: the law turns on a fact the
    # lease does not state (e.g. which prescribed form a 5-year-plus lease uses). Evaluated after
    # not_applicable_when; the engine answers INSUFFICIENT_DATA / "undetermined", never a breach.
    undetermined_when: str | None = None
    compute: dict[str, str]  # evaluated top to bottom; later lines can use earlier names
    compute_note: str  # why the formula is what it is
    rounding: Literal["half_up", "half_even"] = "half_up"
    tolerance: str = "0.00"  # engineering slack, not a legal value
    breach_when: str

    # What the report gets
    severity: Severity
    params: list[str]  # names passed to the message template
    citation: CitationSpec

    # Where the file came from (written by rulegen/)
    generated_by: str | None = None
    evidence: str | None = None  # path to the evidence JSON, relative to the repo root
    evidence_sha256: str | None = None

    # Sign-off
    certified_by: str | None = None
    certified_on: date | None = None
    enabled: bool = False

    @field_validator("tolerance")
    @classmethod
    def _decimal(cls, v: str) -> str:
        return _check_decimal(v)

    @model_validator(mode="after")
    def _dates_in_order(self) -> "RuleSpec":
        if self.effective_to is not None and self.effective_to <= self.effective_from:
            raise ValueError("effective_to must be after effective_from")
        return self

    def verification(self) -> Verification:
        """The weakest status across the constants and the citation.

        A rule is only as trustworthy as its least-checked value.
        """
        statuses = [c.status for c in self.constants.values()] + [self.citation.status]
        levels = [_VERIFICATION[s] for s in statuses]
        return min(levels, key=lambda v: _STRENGTH[v])

    def pending_items(self) -> list[str]:
        """Every legal value still waiting for review, e.g. ["constants.rent_threshold"]."""
        items = []
        for name, const in self.constants.items():
            if const.status == PENDING_LEGAL_REVIEW:
                items.append(f"constants.{name}")
        if self.citation.status == PENDING_LEGAL_REVIEW:
            items.append("citation")
        return items
