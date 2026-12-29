"""Model-facing output schema. The model returns what is PRINTED, never a converted value.

Written to satisfy OpenAI strict Structured Outputs (every property required, no extra
properties; "absent" is expressed as null) — `tests/test_schema_prompts.py` checks this.

One schema per released prompt (`SCHEMAS`): a cassette recorded with `extract_v1` holds a
v1-shaped answer, so replaying it must validate against the v1 shape.
"""

from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field


class RawField(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    as_printed: str | None = Field(
        description="Copy exactly as printed, incl. $ and commas. null if absent or unreadable."
    )
    page: int | None = Field(description="1-based page where it appears. null if absent.")


class VlmLeaseOutput(BaseModel):
    """extract_v1: the six core fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    is_residential_rental_agreement: bool
    rent_amount: RawField
    rent_period: Literal["week", "fortnight", "calendar_month", "unknown"] | None
    bond_amount: RawField
    agreement_date: RawField
    start_date: RawField
    end_date: RawField  # null for periodic agreements


class VlmLeaseOutputV2(VlmLeaseOutput):
    """extract_v2: the six core fields plus the lease facts (contract 1.5.0, D32)."""

    other_security_amounts: list[RawField] = Field(
        description="Each amount of money other than the bond that the renter pays as security "
        "or a deposit (pet deposit, key bond, amenities bond...). Empty list if none."
    )
    advance_rent: RawField
    bond_paid_date: RawField
    bond_lodged_date: RawField
    bond_lodgement: Literal["lodged", "not_lodged", "not_stated"] | None
    notice_date: RawField
    increase_effective_date: RawField
    increase_interval: RawField
    increase_notice: RawField


SCHEMAS: Final[dict[str, type[VlmLeaseOutput]]] = {
    "extract_v1": VlmLeaseOutput,
    "extract_v2": VlmLeaseOutputV2,
}
SCHEMA: Final[dict[str, Any]] = VlmLeaseOutput.model_json_schema()  # extract_v1's, kept for callers
SCHEMA_NAME: Final = "lease_fields"


def output_model(prompt_version: str) -> type[VlmLeaseOutput]:
    """The answer shape a prompt version asks for. Raises KeyError for an unknown version."""
    return SCHEMAS[prompt_version]


def json_schema(prompt_version: str) -> dict[str, Any]:
    """The JSON schema sent to the model with that prompt version."""
    return output_model(prompt_version).model_json_schema()
