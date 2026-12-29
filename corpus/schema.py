"""Manifest records shared by the corpus generator and evaluation."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from latch.contracts import (
    BBox,
    ClauseCategory,
    Era,
    FieldName,
    Outcome,
    Risk,
    RuleId,
    TimelineInput,
    canonical,
)


class ExpectedRule(BaseModel):
    """The expected outcome and selected version of one rule."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    outcome: Outcome
    rule_version: int | None


class ManifestClause(BaseModel):
    """A synthetic clause with its expected classification."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ordinal: int = Field(ge=0)
    text: str
    category: ClauseCategory
    risk: Risk
    bank_id: str | None


class ManifestCase(BaseModel):
    """One labelled document; its path is relative to corpus/out."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    case_id: str
    base_id: str
    source: Literal["synthetic", "organic"]
    tier: Literal["clean", "scan", "photo"]
    era: Era
    seed: int
    generator_version: str

    template: str
    template_sha256: str
    document: str
    document_sha256: str
    content_type: Literal["application/pdf"]

    truth_fields: dict[FieldName, str | None]
    truth_timeline: TimelineInput
    field_boxes: dict[FieldName, BBox | None]

    occluded_fields: list[FieldName] = Field(default_factory=list)
    injected: list[dict[str, str]] = Field(default_factory=list)
    clauses: list[ManifestClause]
    expected_rules: dict[RuleId, ExpectedRule]
    pii: list[str]
    # The premises address as printed (P8.2): scored separately from `pii` by the
    # privacy recall test, because redacting it is a setting (`redact_addresses`).
    addresses: list[str] = Field(default_factory=list)
    ci_subset: bool = False

    @model_validator(mode="after")
    def validate_truth_fields(self) -> "ManifestCase":
        """Require canonical money, date and rent-period strings."""
        for name, value in self.truth_fields.items():
            if value is not None and canonical(name, value) != value:
                raise ValueError(f"{name}: truth value is not canonical")
        return self
