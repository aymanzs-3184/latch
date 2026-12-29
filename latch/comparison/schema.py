"""Additive comparison API models; existing lease-check contracts stay unchanged."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from latch.contracts import Report, ReportItem

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_ENCODED = 4 * ((MAX_FILE_BYTES + 2) // 3)
MAX_BODY_BYTES = 2 * MAX_ENCODED + 4096
ContentType = Literal[
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "image/jpeg",
    "image/png",
]
ChangeKind = Literal["added", "removed", "modified", "unchanged"]


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ComparisonFile(FrozenModel):
    filename: str = Field(min_length=1, max_length=200)
    content_type: ContentType
    data_base64: str = Field(min_length=4, max_length=MAX_ENCODED)


class ComparisonRequest(FrozenModel):
    old: ComparisonFile
    new: ComparisonFile


class Section(FrozenModel):
    """Verbatim segmented text with its one-based starting page and zero-based ordinal."""

    text: str
    page: int | None = None
    ordinal: int
    reference: str | None = None


class TextSpan(FrozenModel):
    kind: Literal["equal", "delete", "insert"]
    text: str


class Change(FrozenModel):
    kind: ChangeKind
    old: Section | None = None
    new: Section | None = None
    old_spans: tuple[TextSpan, ...] = ()
    new_spans: tuple[TextSpan, ...] = ()
    moved: bool = False


class DocumentSummary(FrozenModel):
    filename: str
    pages: int
    sections: int
    ocr_pages: tuple[int, ...] = ()


class ComparisonResult(FrozenModel):
    old: DocumentSummary
    new: DocumentSummary
    changes: tuple[Change, ...]
    counts: dict[ChangeKind, int]
    warnings: tuple[str, ...] = ()
    matching_method: Literal["local-semantic"] = "local-semantic"
    model_revision: str
    extracted_text_changed: bool
    old_text_spans: tuple[TextSpan, ...]
    new_text_spans: tuple[TextSpan, ...]


# --- risk change between two finished lease checks (GET /v1/comparisons/risk) ---------------

# removed/added: the issue is in one version only. reduced/increased: in both, at another
# severity. remaining: in both (or the wording is unchanged). unclear: one side could not
# assess it (missing information, rule off), so the change is not credited either way.
RiskChangeKind = Literal["removed", "added", "reduced", "increased", "remaining", "unclear"]
RiskReason = Literal[
    "clause_removed",  # the flagged clause has no counterpart in the updated lease
    "clause_added",  # a flagged clause with no counterpart in the old lease
    "clause_reworded",  # matched clause, different wording
    "same_wording",  # matched clause, same wording: never credited to the update
    "rule_assessed",  # the rule assessed both versions
    "rule_not_assessed",  # the rule could not assess one version
]
RiskDirection = Literal["improved", "worsened", "mixed", "unchanged"]


class RiskChange(FrozenModel):
    """One report item followed across versions. Items are the rule engine's and classifier's
    own report items; nothing here decides legality."""

    kind: RiskChangeKind
    reason: RiskReason
    origin: Literal["rule", "clause"]
    old: ReportItem | None = None
    new: ReportItem | None = None


class SeverityCounts(FrozenModel):
    high: int = 0
    medium: int = 0
    low: int = 0


class RiskComparison(FrozenModel):
    """Both versions' full reports, and how the update moved their flagged items."""

    direction: RiskDirection
    removed: SeverityCounts  # risk averted by the update, by the old item's severity
    added: SeverityCounts  # risk the update brings, by the new item's severity
    changes: tuple[RiskChange, ...]
    old_report: Report
    new_report: Report
