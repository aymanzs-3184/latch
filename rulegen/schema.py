"""Stage 5 — the shape of what an extraction route returns.

Spec: `docs/plans/rule_authoring.md` §3 stage 5. These are the only types a model is allowed
to fill in, and they are deliberately narrow: a **value** and a **verbatim quote** of the text
it came from. There is no field for a conclusion, a calculation or an opinion, because the
architecture rule ("the model is a sensor, not a judge") applies to rule authoring too.

Every route — A (Claude), B (a different model family, Phase 4) and C (official guidance,
Phase 4) — returns the same `RuleExtraction`, so the cross-route checks V4, V5 and V6 are
plain equality on `ParamValue.value` rather than any kind of fuzzy agreement.

The quote is what makes the whole scheme checkable. V2 looks for it, character for character,
in the stored text of that exact version; V3 looks for the value inside the quote. A model that
invents a number has to invent a quote to go with it, and the quote is checked against the Act.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# The units a rule value can be measured in. `targets.yaml` declares one per param, and the
# compiled YAML's expressions assume it, so a changed unit is a changed rule, not a new value.
Unit = Literal["AUD_per_week", "days", "weeks", "months", "business_days"]

# How long a quote may be. Long enough for a subsection, short enough that "quote the passage
# this number comes from" cannot become "quote the section".
MAX_QUOTE_CHARS = 400


class Quote(BaseModel):
    """A passage copied character-for-character out of one version of one provision."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    act_id: str
    section_id: str
    version_label: str  # "098", "079A" — the site's own identifier, as `legal` stores it
    text: str = Field(max_length=MAX_QUOTE_CHARS)

    @property
    def label(self) -> str:
        return f"{self.act_id} s{self.section_id} v{self.version_label}"


class ParamValue(BaseModel):
    """One value the rule needs, as read out of the text — or an honest "not stated here"."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str  # one of the names in targets.yaml `params`
    value: str | None  # "900.00", "90", "12", "10"; None when this text does not state it
    unit: Unit
    quote: Quote | None = None
    # Set when the text defers to another instrument — "the prescribed amount" — instead of
    # giving a number. `value` stays None and the discovery stage's reference hop is what
    # finds the instrument that does state it.
    defined_by_reference: str | None = None

    @field_validator("value")
    @classmethod
    def _plain_number(cls, v: str | None) -> str | None:
        """A value is digits and at most one dot. No "$", no "per week", no "90 days".

        Units live in `unit` and currency is implied by it. Letting "$900" through would make
        V3 (the value appears inside its quote) and the compiler's `Decimal(value)` disagree
        about what the value even is.
        """
        if v is None:
            return v
        if not v or v.count(".") > 1 or not v.replace(".", "", 1).isdigit():
            raise ValueError(f"not a plain decimal: {v!r}")
        return v


class RuleExtraction(BaseModel):
    """One route's reading of one rule over one interval."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_id: str
    interval_id: str
    params: list[ParamValue]
    # Does this text impose this rule at all? False for a period where the provision existed
    # but said something else entirely — then no YAML file is written and the engine answers
    # NOT_ASSESSED / no_version_in_force rather than guessing.
    rule_applies: bool
    # Does the text add a condition or exception the template's shape cannot express? True
    # forces `enabled: false`, because a rule whose shape is wrong is wrong however good its
    # numbers are.
    structural_change: bool
    structural_quotes: list[Quote] = []
    # Free-text note from the route, carried into the evidence file for a human to read.
    # Never parsed, never allowed to affect a decision.
    notes: str = ""

    def param(self, name: str) -> ParamValue | None:
        for p in self.params:
            if p.name == name:
                return p
        return None

    @property
    def values(self) -> dict[str, str | None]:
        """{param name: value} — what V4/V5/V6 compare between routes."""
        return {p.name: p.value for p in self.params}


class RouteResult(BaseModel):
    """The samples a route produced for one interval, and the reading they voted for.

    Kept separate from `RuleExtraction` so the evidence file can show *every* sample. V4
    (self-consistency) is a statement about this object, not about the winner.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    route: Literal["a", "b", "c"]
    rule_id: str
    interval_id: str
    model: str  # exactly what produced it; see extract_a.MODEL_* and SESSION_MODEL
    prompt_version: str
    samples: list[RuleExtraction]
    consensus: RuleExtraction | None  # None when the samples could not agree
    agreement: dict[str, int]  # {param name: how many samples voted for the winning value}

    @property
    def unanimous(self) -> bool:
        """V4: every sample read every value the same way."""
        return bool(self.samples) and all(
            count == len(self.samples) for count in self.agreement.values()
        )

    def to_json(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


__all__ = [
    "MAX_QUOTE_CHARS",
    "ParamValue",
    "Quote",
    "RouteResult",
    "RuleExtraction",
    "Unit",
]
