"""Rule-engine output: results, flags and the determination."""

from __future__ import annotations

from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator

from .timeline import Timeline
from .types import (
    CONTRACT_VERSION,
    ClauseId,
    Mode,
    Outcome,
    RuleId,
    SectionId,
    Severity,
    TemporalAnchor,
)

Verification = Literal["pending", "machine_verified", "certified"]
# pending          = drafted, some check failed or not yet run  -> rule cannot be enabled
# machine_verified = every rulegen check passed (rule_authoring.md §5), no human sign-off
# certified        = a lawyer signed it off (certified_by set)


class Citation(BaseModel):
    model_config = ConfigDict(frozen=True)
    act_id: str = "rta1997vic"  # instrument id: rta1997vic | rtr2021vic | iola1984vic ...
    section_id: SectionId | None  # section, or regulation number for a regulation
    act_version: int | None  # version of `act_id` in force at the rule's boundary
    verification: Verification

    @property
    def pending_review(self) -> bool:
        """Kept so existing readers keep working; `verification` is the stored field."""
        return self.verification == "pending"

    @model_validator(mode="after")
    def _complete(self) -> Citation:
        if not self.pending_review and (self.section_id is None or self.act_version is None):
            raise ValueError("a non-pending citation needs section_id and act_version")
        return self


class SectionText(BaseModel):
    model_config = ConfigDict(frozen=True)
    act_id: str
    section_id: SectionId
    heading: str
    body: str
    version_no: int
    valid_from: date
    valid_to: date | None  # exclusive
    text_sha: str


class RuleResult(BaseModel):
    model_config = ConfigDict(frozen=True)
    rule_id: RuleId
    rule_version: int | None  # None when no version in force
    enabled: bool
    anchor: TemporalAnchor
    anchor_date: date | None
    outcome: Outcome  # never REVIEW from a rule in v1
    reason_code: str  # "cap_exceeded", "within_cap", "missing_input:bond_amount", ...
    severity: Severity
    inputs: dict[str, str]  # canonical strings of every input used
    computed: dict[str, str]  # e.g. {"cap": "2686.67", "tolerance": "10.00"}
    citation: Citation | None
    message_key: str  # "rule.vic.bond.maximum.breach"
    params: dict[str, str]  # values for the message template


class Flag(BaseModel):
    model_config = ConfigDict(frozen=True)
    flag_id: str  # "rule:vic.bond.maximum@1" | "clause:c0007"  (deterministic)
    origin: Literal["rule", "classifier"]
    outcome: Outcome
    severity: Severity
    rule_id: RuleId | None = None
    clause_id: ClauseId | None = None
    citation: Citation | None = None
    message_key: str
    params: dict[str, str] = {}

    @model_validator(mode="after")
    def _sensor_not_judge(self) -> Flag:
        if self.outcome not in (Outcome.BREACH, Outcome.REVIEW):
            raise ValueError("flags are BREACH or REVIEW only")
        if self.origin == "classifier" and self.outcome is not Outcome.REVIEW:
            raise ValueError("classifier flags must be REVIEW — only rules produce BREACH")
        if self.origin == "rule" and self.rule_id is None:
            raise ValueError("rule flags need rule_id")
        if self.origin == "classifier" and self.clause_id is None:
            raise ValueError("classifier flags need clause_id")
        return self


class Determination(BaseModel):
    """Pure engine output. No ids, no timestamps: the same inputs give byte-identical JSON.

    The DB row id becomes the public determination_id.
    """

    model_config = ConfigDict(frozen=True)
    document_id: UUID
    timeline: Timeline
    mode: Mode
    results: tuple[RuleResult, ...]  # sorted by rule_id
    flags: tuple[Flag, ...]  # rule flags (by rule_id) then clause flags (by clause_id)
    rule_pack_sha: str
    engine_version: str
    contract_version: str = CONTRACT_VERSION

    @model_validator(mode="after")
    def _production_hides_disabled(self) -> Determination:
        if self.mode == "production":
            enabled = {r.rule_id for r in self.results if r.enabled}
            for f in self.flags:
                if f.origin == "rule" and f.rule_id not in enabled:
                    raise ValueError(f"production flag from disabled rule {f.rule_id}")
        return self
