"""The dates that select rule versions."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, model_validator

from .types import TemporalAnchor


class Timeline(BaseModel):
    """The dates that select rule versions.

    agreement_date comes from the (gated) extraction; assessment_date is 'today' in
    Australia/Melbourne, supplied by the pipeline — the engine never reads a clock.
    notice/bond dates come from the user.
    """

    model_config = ConfigDict(frozen=True)
    agreement_date: date
    assessment_date: date
    notice_date: date | None = None  # when a rent-increase notice was served
    bond_paid_date: date | None = None
    increase_effective_date: date | None = None  # event date, NOT an anchor
    bond_lodged_date: date | None = None  # event date (RTBA receipt), NOT an anchor

    def date_for(self, anchor: TemporalAnchor) -> date | None:
        """The date a rule anchored on `anchor` is assessed against (None if unknown)."""
        # enum values are exactly the field names, so no table can drift out of date
        return getattr(self, anchor.value)  # type: ignore[no-any-return]

    @model_validator(mode="after")
    def _order(self) -> Timeline:
        if self.agreement_date > self.assessment_date:
            raise ValueError("agreement_date after assessment_date")
        return self
