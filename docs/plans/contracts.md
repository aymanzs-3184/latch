# contracts.md — `latch/contracts/`

**Shared surface. Two approvals to change after Phase 0.** Written by the Phase 0
driver, reviewed line-by-line by all four people, because every folder codes
against it for the next three weeks.

Rules for this package:
- Pure data + pure validation. No I/O, no imports from other `latch.*` packages
  (enforced by `.importlinter`). Dependencies: stdlib + pydantic only.
- Every model crossing a boundary is `frozen=True` and round-trips through JSON.
- Anything natural-language is a key, never prose (except `Report`, which *is* prose).
- `CONTRACT_VERSION` is bumped on every change and written into every audit row.

## Files

```
latch/contracts/
  __init__.py          re-exports everything below
  types.py             ids, enums, Money, field kinds, canonical value format
  timeline.py          Timeline
  extraction.py        DocumentRef, Word, PageText, RenderedDocument, BBox,
                       ExtractedField, LeaseExtraction
  clause.py            Clause, ClauseLabel, ClauseCategory, Risk, ConcernCode
  determination.py     Citation, SectionText, RuleResult, Flag, Determination
  report.py            Report, ReportItem, Referral, Verdict        (added vs arch doc)
  http.py              API request/response DTOs                    (added vs arch doc)
  audit.py             AuditEvent                                   (added vs arch doc)
  ports.py             runtime_checkable Protocols, one per component
  fixtures/            golden JSON for every object + lease_sample.pdf
  tests/
```

---

## `types.py`

```python
from __future__ import annotations
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Final, Literal, NewType
from pydantic import Field, PlainSerializer

CONTRACT_VERSION: Final = "1.0.0"

SectionId = NewType("SectionId", str)    # "31", "44", "91ZZA" — no "s" prefix, no subsection
RuleId    = NewType("RuleId", str)       # "vic.bond.maximum"
ClauseId  = NewType("ClauseId", str)     # "c0007" — zero-padded ordinal within a document
Locale    = Literal["en", "zh-Hans"]
Mode      = Literal["production", "evaluation"]

CENT: Final = Decimal("0.01")

def to_money(v: str | Decimal | int) -> Decimal:
    """Parse a plain decimal string ('620', '620.5', '620.00') to 2dp, half-up.
    Does NOT accept '$' or ','; free-text parsing belongs to latch.extraction."""
    try:
        d = Decimal(str(v))
    except InvalidOperation as e:
        raise ValueError(f"not a decimal: {v!r}") from e
    if not d.is_finite() or d < 0:
        raise ValueError(f"invalid money: {v!r}")
    return d.quantize(CENT, rounding=ROUND_HALF_UP)

Money = Annotated[
    Decimal,
    Field(ge=0, max_digits=12, decimal_places=2),
    PlainSerializer(lambda d: f"{d:.2f}", return_type=str, when_used="json"),
]

class Outcome(StrEnum):
    COMPLIANT         = "compliant"
    BREACH            = "breach"             # rule engine only
    REVIEW            = "review"             # "worth asking about"
    NOT_APPLICABLE    = "not_applicable"     # rule's not_applicable_when fired
    INSUFFICIENT_DATA = "insufficient_data"  # a required input or anchor date missing
    NOT_ASSESSED      = "not_assessed"       # rule disabled, or no version in force

class Severity(StrEnum):
    HIGH = "high"; MEDIUM = "medium"; LOW = "low"

class TemporalAnchor(StrEnum):
    AGREEMENT_DATE  = "agreement_date"
    ASSESSMENT_DATE = "assessment_date"
    NOTICE_DATE     = "notice_date"
    BOND_PAID_DATE  = "bond_paid_date"

class Era(StrEnum):
    PRE_2021  = "pre_2021"          # < 2021-03-29 : tenant / landlord
    FROM_2021 = "from_2021_03_29"   # Act v098
    FROM_2025 = "from_2025_11_25"   # Act v111

class FieldName(StrEnum):           # the six extracted fields (D4 — ratify in Phase 0)
    RENT_AMOUNT    = "rent_amount"      # as printed, per rent_period
    RENT_PERIOD    = "rent_period"
    BOND_AMOUNT    = "bond_amount"
    AGREEMENT_DATE = "agreement_date"   # date the agreement was made/signed
    START_DATE     = "start_date"
    END_DATE       = "end_date"         # None for periodic agreements
    # 1.5.0 (D32): optional lease facts, read from the agreement's own terms. An extraction may
    # omit them (absent, confidence 1.0). CORE_FIELDS is the six above.
    OTHER_SECURITY_AMOUNT = "other_security_amount"  # total of every deposit besides the bond
    ADVANCE_RENT_AMOUNT = "advance_rent_amount"; ADVANCE_RENT_PERIOD = "advance_rent_period"
    BOND_PAID_DATE = "bond_paid_date"; BOND_LODGED_DATE = "bond_lodged_date"
    BOND_LODGEMENT = "bond_lodgement"                # BondLodgement: lodged | not_lodged
    NOTICE_DATE = "notice_date"; INCREASE_EFFECTIVE_DATE = "increase_effective_date"
    INCREASE_INTERVAL = "increase_interval"; INCREASE_NOTICE = "increase_notice"  # durations

class RentPeriod(StrEnum):
    WEEK = "week"; FORTNIGHT = "fortnight"; CALENDAR_MONTH = "calendar_month"

class FieldKind(StrEnum):
    MONEY = "money"; DATE = "date"; ENUM = "enum"
    DURATION = "duration"   # 1.5.0: canonical "6 weeks" / "1 month" (canonical_duration)

FIELD_KINDS: Final = MappingProxyType({
    FieldName.RENT_AMOUNT: FieldKind.MONEY,
    FieldName.RENT_PERIOD: FieldKind.ENUM,
    FieldName.BOND_AMOUNT: FieldKind.MONEY,
    FieldName.AGREEMENT_DATE: FieldKind.DATE,
    FieldName.START_DATE: FieldKind.DATE,
    FieldName.END_DATE: FieldKind.DATE,
})

Fact = Decimal | date | str

def canonical(name: FieldName, value: str) -> str:
    """The ONE canonical string format for a field value. Money '620.00',
    date ISO 'YYYY-MM-DD', enum its value. Raises ValueError if unparsable."""
    kind = FIELD_KINDS[name]
    if kind is FieldKind.MONEY:
        return f"{to_money(value):.2f}"
    if kind is FieldKind.DATE:
        return date.fromisoformat(value).isoformat()
    return RentPeriod(value).value

def parse_fact(name: FieldName, value: str) -> Fact:
    kind = FIELD_KINDS[name]
    if kind is FieldKind.MONEY:
        return to_money(value)
    if kind is FieldKind.DATE:
        return date.fromisoformat(value)
    return RentPeriod(value)
```

## `timeline.py`

```python
from datetime import date
from pydantic import BaseModel, ConfigDict, model_validator
from .types import TemporalAnchor

class Timeline(BaseModel):
    """The dates that select rule versions. agreement_date comes from the (gated)
    extraction; assessment_date is 'today' in Australia/Melbourne, supplied by the
    pipeline — the engine never reads a clock. notice/bond dates come from the user."""
    model_config = ConfigDict(frozen=True)
    agreement_date: date
    assessment_date: date
    notice_date: date | None = None              # when a rent-increase notice was served
    bond_paid_date: date | None = None
    increase_effective_date: date | None = None  # event date, NOT an anchor
    bond_lodged_date: date | None = None         # event date (RTBA receipt), NOT an anchor

    def date_for(self, anchor: TemporalAnchor) -> date | None:
        return getattr(self, anchor.value)  # type: ignore[no-any-return]  # enum values == field names

    @model_validator(mode="after")
    def _order(self) -> "Timeline":
        if self.agreement_date > self.assessment_date:
            raise ValueError("agreement_date after assessment_date")
        return self
```

## `extraction.py`

```python
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .types import Fact, FieldName, canonical, parse_fact

class DocumentRef(BaseModel):
    model_config = ConfigDict(frozen=True)
    document_id: UUID
    case_id: UUID
    raw_key: str                # object-store key under raw/ (24h lifecycle)
    content_type: str
    sha256: str | None = None   # filled by the pipeline after download
    page_count: int | None = None

class Word(BaseModel):
    """Coordinates normalised to [0,1], origin top-left of the page image."""
    model_config = ConfigDict(frozen=True)
    text: str
    x0: float; y0: float; x1: float; y1: float
    bold: bool = False              # 1.3.0: bold font (PDF text layer only)
    paragraph: int | None = None    # 1.3.0: tagged-PDF paragraph id, unique per document

class PageText(BaseModel):
    model_config = ConfigDict(frozen=True)
    page: int = Field(ge=1)
    source: Literal["pdf_text_layer", "ocr"]
    text: str                    # words joined with single spaces / newlines
    words: tuple[Word, ...] = ()
    ocr_mean_conf: float | None = None

class RenderedDocument(BaseModel):
    model_config = ConfigDict(frozen=True)
    pages: tuple[PageText, ...]
    page_images_png: tuple[bytes, ...]   # same order/length as pages; 150–200 dpi

class BBox(BaseModel):
    model_config = ConfigDict(frozen=True)
    page: int = Field(ge=1)
    x0: float = Field(ge=0, le=1); y0: float = Field(ge=0, le=1)
    x1: float = Field(ge=0, le=1); y1: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _ordered(self) -> "BBox":
        if self.x0 > self.x1 or self.y0 > self.y1:
            raise ValueError("bbox corners out of order")
        return self

class ExtractedField(BaseModel):
    model_config = ConfigDict(frozen=True)
    name: FieldName
    value: str | None                      # canonical() format, or None = absent in lease
    confidence: float = Field(ge=0, le=1)  # final, after agreement × text check
    source: Literal["model", "user"]
    samples: tuple[str | None, ...] = ()   # canonical per-sample values (model only)
    agreement: float | None = None         # 1.0 / 0.66 / 0.0
    found_in_text: bool | None = None      # None = check not applicable (enum fields)
    bbox: BBox | None = None               # from the text-layer match, never the model

    @model_validator(mode="after")
    def _canonical(self) -> "ExtractedField":
        if self.value is not None and canonical(self.name, self.value) != self.value:
            raise ValueError(f"{self.name}: value not canonical: {self.value!r}")
        if self.source == "user" and self.confidence != 1.0:
            raise ValueError("user-entered fields have confidence 1.0")
        return self

    def fact(self) -> Fact | None:
        return None if self.value is None else parse_fact(self.name, self.value)

class LeaseExtraction(BaseModel):
    model_config = ConfigDict(frozen=True)
    document_id: UUID
    fields: dict[FieldName, ExtractedField]
    model_id: str
    prompt_version: str                    # "extract_v1"

    @model_validator(mode="after")
    def _all_six(self) -> "LeaseExtraction":
        missing = set(FieldName) - set(self.fields)
        if missing:
            raise ValueError(f"missing fields: {sorted(missing)}")
        return self

    def below(self, threshold: float) -> list[FieldName]:
        """Fields the student must confirm. Order = FieldName declaration order."""
        return [n for n in FieldName
                if self.fields[n].source == "model" and self.fields[n].confidence < threshold]

    def with_answers(self, answers: dict[FieldName, str | None]) -> "LeaseExtraction":
        new = dict(self.fields)
        for n, v in answers.items():
            new[n] = ExtractedField(name=n, value=None if v is None else canonical(n, v),
                                    confidence=1.0, source="user",
                                    bbox=self.fields[n].bbox)
        return self.model_copy(update={"fields": new})

    def facts(self, threshold: float) -> dict[str, Fact]:
        """Only values that passed the gate. The ONLY way values reach the engine."""
        out: dict[str, Fact] = {}
        for n, f in self.fields.items():
            if (f.source == "user" or f.confidence >= threshold) and (v := f.fact()) is not None:
                out[n.value] = v
        return out
```

## `clause.py`

```python
from enum import StrEnum
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field
from .extraction import BBox
from .types import ClauseId

class ClauseCategory(StrEnum):
    BOND = "bond"; RENT_INCREASE = "rent_increase"; REPAIRS = "repairs"; ENTRY = "entry"
    FEES = "fees"; BREAK_LEASE = "break_lease"; OTHER = "other"

class Risk(StrEnum):
    OK = "ok"; REVIEW = "review"

class Clause(BaseModel):
    model_config = ConfigDict(frozen=True)
    clause_id: ClauseId
    document_id: UUID
    ordinal: int = Field(ge=0)
    text: str                                   # REDACTED text
    page: int | None = None
    bbox: BBox | None = None
    item_ref: str | None = None                 # Form 1 item, e.g. "7" or "additional-3"
    section: Literal["standard", "additional_terms", "unknown"] = "unknown"

class ClauseLabel(BaseModel):
    model_config = ConfigDict(frozen=True)
    clause_id: ClauseId
    category: ClauseCategory
    risk: Risk
    category_scores: dict[ClauseCategory, float]   # softmax, sums to ~1
    risk_score: float = Field(ge=0, le=1)          # P(review)
    model_id: str                                  # e.g. "deberta-v3-small@<sha12>"
    concern: ConcernCode | None = None             # 1.4.0: why a review clause is worth asking
                                                   # about (24 closed codes); review labels only
```

## `determination.py`

```python
from datetime import date
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, model_validator
from .timeline import Timeline
from .types import (CONTRACT_VERSION, ClauseId, Mode, Outcome, RuleId, SectionId,
                    Severity, TemporalAnchor)

Verification = Literal["pending", "machine_verified", "certified"]
# pending          = drafted, some check failed or not yet run  → rule cannot be enabled
# machine_verified = every rulegen check passed (rule_authoring.md §5), no human sign-off
# certified        = a lawyer signed it off (certified_by set)

class Citation(BaseModel):
    model_config = ConfigDict(frozen=True)
    act_id: str = "rta1997vic"         # instrument id: rta1997vic | rtr2021vic | iola1984vic …
    section_id: SectionId | None       # section, or regulation number for a regulation
    act_version: int | None            # version of `act_id` in force at the rule's boundary
    verification: Verification

    @property
    def pending_review(self) -> bool:
        return self.verification == "pending"

    @model_validator(mode="after")
    def _complete(self) -> "Citation":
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
    valid_to: date | None          # exclusive
    text_sha: str

class RuleResult(BaseModel):
    model_config = ConfigDict(frozen=True)
    rule_id: RuleId
    rule_version: int | None          # None when no version in force
    enabled: bool
    anchor: TemporalAnchor
    anchor_date: date | None
    outcome: Outcome                  # never REVIEW from a rule in v1
    reason_code: str                  # "cap_exceeded", "within_cap", "rent_over_threshold",
                                      # "missing_input:bond_amount", "no_version_in_force", "disabled"
    severity: Severity
    inputs: dict[str, str]            # canonical strings of every input used
    computed: dict[str, str]          # e.g. {"cap": "2686.67", "tolerance": "10.00"}
    citation: Citation | None
    message_key: str                  # "rule.vic.bond.maximum.breach"
    params: dict[str, str]            # values for the message template

class Flag(BaseModel):
    model_config = ConfigDict(frozen=True)
    flag_id: str                      # "rule:vic.bond.maximum@1" | "clause:c0007"  (deterministic)
    origin: Literal["rule", "classifier"]
    outcome: Outcome
    severity: Severity
    rule_id: RuleId | None = None
    clause_id: ClauseId | None = None
    citation: Citation | None = None
    message_key: str
    params: dict[str, str] = {}

    @model_validator(mode="after")
    def _sensor_not_judge(self) -> "Flag":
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
    The DB row id becomes the public determination_id."""
    model_config = ConfigDict(frozen=True)
    document_id: UUID
    timeline: Timeline
    mode: Mode
    results: tuple[RuleResult, ...]    # sorted by rule_id
    flags: tuple[Flag, ...]            # rule flags (by rule_id) then clause flags (by clause_id)
    rule_pack_sha: str
    engine_version: str
    contract_version: str = CONTRACT_VERSION

    @model_validator(mode="after")
    def _production_hides_disabled(self) -> "Determination":
        if self.mode == "production":
            enabled = {r.rule_id for r in self.results if r.enabled}
            for f in self.flags:
                if f.origin == "rule" and f.rule_id not in enabled:
                    raise ValueError(f"production flag from disabled rule {f.rule_id}")
        return self
```

## `report.py`

```python
class Verdict(StrEnum):
    ISSUES_FOUND = "issues_found"            # ≥1 enabled-rule BREACH
    WORTH_ASKING = "worth_asking"            # no BREACH, ≥1 REVIEW
    NO_ISSUES_IN_SCOPE = "no_issues_in_scope"
    COULD_NOT_ASSESS = "could_not_assess"    # every enabled rule INSUFFICIENT_DATA/NOT_ASSESSED

class ReportItem(BaseModel):   # frozen
    flag_id: str
    outcome: Outcome
    severity: Severity
    title: str
    body: str
    quoted_clause: str | None = None
    citation_label: str | None = None       # "s 31, Residential Tenancies Act 1997 (Vic), as in force on 1 March 2024"
    citation_excerpt: str | None = None     # ≤ 400 chars of SectionText.body
    next_action: str

class Referral(BaseModel):     # frozen
    key: str                                # "cav", "rdrv", "tenants_vic"
    name: str
    url: str
    reason: str

class Report(BaseModel):       # frozen
    document_id: UUID
    locale: Locale
    verdict: Verdict
    headline: str
    summary: str
    items: tuple[ReportItem, ...]
    checked: tuple[str, ...]                # plain-language list of what was checked
    not_checked: tuple[str, ...]            # and what was not — always non-empty
    referrals: tuple[Referral, ...]
    disclaimer: str
    rule_pack_sha: str
    engine_version: str
```

## `http.py` — the web↔api contract

```python
MAX_UPLOAD_BYTES: Final = 15 * 1024 * 1024
CASE_COOKIE: Final = "latch_case"          # httpOnly, Secure, SameSite=Lax
UploadContentType = Literal["application/pdf", "image/jpeg", "image/png", "image/heic"]

class CreateDocumentRequest(BaseModel):
    filename: str = Field(max_length=200)
    content_type: UploadContentType
    size_bytes: int = Field(gt=0, le=MAX_UPLOAD_BYTES)

class PresignedUpload(BaseModel):
    url: str
    method: Literal["PUT"] = "PUT"
    headers: dict[str, str]                 # must be sent verbatim (Content-Type, etc.)
    expires_at: datetime

class CreateDocumentResponse(BaseModel):
    document_id: UUID
    upload: PresignedUpload

class TimelineInput(BaseModel):
    notice_date: date | None = None
    bond_paid_date: date | None = None
    increase_effective_date: date | None = None
    bond_lodged_date: date | None = None

class StartCheckRequest(BaseModel):
    timeline: TimelineInput = TimelineInput()
    locale: Locale = "en"

class JobStatus(StrEnum):
    QUEUED = "queued"; RUNNING = "running"; NEEDS_INPUT = "needs_input"
    SUCCEEDED = "succeeded"; FAILED = "failed"

class Stage(StrEnum):
    RENDER = "render"; REDACT = "redact"; EXTRACT = "extract"; GATE = "gate"
    CLASSIFY = "classify"; RULES = "rules"; REPORT = "report"; DONE = "done"

class JobView(BaseModel):
    job_id: UUID
    document_id: UUID
    status: JobStatus
    stage: Stage
    determination_id: UUID | None = None
    error_code: str | None = None           # stable codes: "unreadable_document", "not_a_lease", "internal"
    poll_after_ms: int = 1500

class ReviewField(BaseModel):
    name: FieldName
    kind: FieldKind
    proposed_value: str | None
    confidence: float
    page_image_url: str | None              # presigned GET of the REDACTED page image
    bbox: BBox | None
    options: tuple[str, ...] | None = None  # enum choices

class ReviewView(BaseModel):
    job_id: UUID
    fields: tuple[ReviewField, ...]

class AnswersRequest(BaseModel):
    answers: dict[FieldName, str | None]    # canonical strings; server re-validates with canonical()

class ProblemDetail(BaseModel):             # RFC 9457, media type application/problem+json
    type: str = "about:blank"
    title: str
    status: int
    code: str
    detail: str | None = None
```

Routes (the api folder implements exactly these; the web folder calls exactly these):

| Method & path | Body → Response | Notes |
|---|---|---|
| `POST /v1/documents` | `CreateDocumentRequest` → `201 CreateDocumentResponse` | sets `latch_case` cookie if absent |
| `POST /v1/documents/{id}/checks` | `StartCheckRequest` → `202 JobView` | verifies the object exists & size |
| `GET /v1/jobs/{id}` | → `200 JobView` | |
| `GET /v1/jobs/{id}/review` | → `200 ReviewView` | 409 unless `needs_input` |
| `POST /v1/jobs/{id}/answers` | `AnswersRequest` → `202 JobView` | re-queues the job at `GATE` |
| `GET /v1/reports/{determination_id}?locale=en` | → `200 Report` | composed on demand, cached |
| `DELETE /v1/documents/{id}` | → `204` | immediate purge |
| `GET /healthz` | → `200 {"ok": true}` | |

All non-2xx responses are `ProblemDetail`. Every `{id}` route checks the resource
belongs to the caller's case (404 — not 403 — otherwise, to avoid id probing).

## `audit.py`

```python
AuditEventType = Literal["extraction", "gate_answer", "determination", "report", "purge"]

class AuditEvent(BaseModel):
    model_config = ConfigDict(frozen=True)
    event_type: AuditEventType
    document_id: UUID
    job_id: UUID | None = None
    determination_id: UUID | None = None
    contract_version: str = CONTRACT_VERSION
    payload: dict[str, JsonValue]   # allow-listed keys only — enforced by latch.db.audit
```

## `ports.py`

```python
from typing import ClassVar, Protocol, runtime_checkable

@runtime_checkable
class ObjectStore(Protocol):
    def presign_put(self, key: str, content_type: str, size_bytes: int,
                    expires_s: int = 600) -> PresignedUpload: ...
    def presign_get(self, key: str, expires_s: int = 600) -> str: ...
    async def head(self, key: str) -> int | None: ...            # size in bytes, None if absent
    async def get_bytes(self, key: str) -> bytes: ...
    async def put_bytes(self, key: str, data: bytes, content_type: str) -> None: ...
    async def delete_prefix(self, prefix: str) -> int: ...

@runtime_checkable
class TextLayerReader(Protocol):
    async def read(self, doc: DocumentRef, data: bytes) -> RenderedDocument: ...

@runtime_checkable
class Redactor(Protocol):
    def redact(self, pages: Sequence[PageText]) -> RedactionResult: ...
    def paint(self, images_png: Sequence[bytes], result: RedactionResult) -> tuple[bytes, ...]: ...

class RedactionSpan(BaseModel):        # frozen; NEVER holds the original text
    kind: Literal["PERSON", "DOB", "PASSPORT", "VISA", "EMAIL", "PHONE", "ADDRESS"]
    placeholder: str                   # "[PERSON_1]" — stable within one document
    page: int
    boxes: tuple[BBox, ...]            # word boxes covered, for painting images

class RedactionResult(BaseModel):      # frozen
    pages: tuple[PageText, ...]        # text with placeholders, words replaced
    spans: tuple[RedactionSpan, ...]

@runtime_checkable
class Extractor(Protocol):
    model_id: str
    prompt_version: str
    async def extract(self, doc: DocumentRef, page_images_png: Sequence[bytes],
                      pages: Sequence[PageText]) -> LeaseExtraction: ...

@runtime_checkable
class Segmenter(Protocol):
    def segment(self, doc: DocumentRef, pages: Sequence[PageText]) -> list[Clause]: ...

@runtime_checkable
class ClauseClassifier(Protocol):
    model_id: str
    def classify(self, clauses: Sequence[Clause]) -> list[ClauseLabel]: ...   # CPU; call in a thread

@runtime_checkable
class RuleEngine(Protocol):
    rule_pack_sha: str
    def determine(self, document_id: UUID, facts: Mapping[str, Fact], timeline: Timeline,
                  labels: Sequence[ClauseLabel], *, mode: Mode = "production") -> Determination: ...

@runtime_checkable
class CitationResolver(Protocol):
    async def resolve(self, citation: Citation, on: date) -> SectionText | None: ...

class ReportContext(BaseModel):        # frozen
    determination: Determination
    clauses: tuple[Clause, ...]
    labels: tuple[ClauseLabel, ...]
    extraction: LeaseExtraction

@runtime_checkable
class ReportComposer(Protocol):
    async def compose(self, ctx: ReportContext, locale: Locale) -> Report: ...

@runtime_checkable
class AuditSink(Protocol):
    async def record(self, event: AuditEvent) -> None: ...

@runtime_checkable
class ClauseStore(Protocol):
    async def save(self, document_id: UUID, clauses: Sequence[Clause],
                   labels: Sequence[ClauseLabel]) -> None: ...          # idempotent (upsert)
    async def load(self, document_id: UUID) -> tuple[list[Clause], list[ClauseLabel]]: ...

@runtime_checkable
class DeterminationStore(Protocol):
    async def save(self, job_id: UUID, d: Determination) -> UUID: ...   # idempotent per job_id
    async def load(self, determination_id: UUID) -> Determination | None: ...

# Phase 2 — shape reserved now so nobody invents a different one.
class RetrievalHit(BaseModel):         # frozen
    section: SectionText
    score: float
    lexical_rank: int | None
    dense_rank: int | None

@runtime_checkable
class Retriever(Protocol):
    async def search(self, query: str, on: date, k: int = 8) -> list[RetrievalHit]: ...
```

Every stub/real implementation class declares `IS_STUB: ClassVar[bool]` (True for stubs).

## `fixtures/`

Hand-written, reviewed in Phase 0, and **the definition of "what my module must
produce / can expect"** until real producers exist.

```
fixtures/
  lease_sample.pdf              1-page synthetic Form 1 (no real PII) — used by e2e-stub
  pages.json                    RenderedDocument minus images (list[PageText])
  extraction_ok.json            LeaseExtraction, all six ≥ 0.85
  extraction_needs_input.json   bond_amount agreement 0.66, found_in_text=false → 0.5
  clauses.json                  list[Clause], 8 clauses incl. 2 additional terms
  labels.json                   list[ClauseLabel], one REVIEW (fees)
  determination_breach.json     bond over cap (evaluation mode, so rule may be disabled)
  determination_clean.json      all compliant
  report_en.json                Report for determination_breach
  timeline.json
```

## Tests (`latch/contracts/tests/`)

- `test_fixtures_roundtrip.py` — every fixture parses, re-serialises, parses equal.
- `test_flag_invariants.py` — classifier + BREACH raises; rule flag without id raises;
  production determination with flag from disabled rule raises.
- `test_canonical.py` — hypothesis: `canonical(canonical(x)) == canonical(x)`;
  money never accepts `$`, `,`, negatives, NaN; dates reject `2024-02-30`.
- `test_extraction_gate.py` — `facts(0.85)` excludes a 0.66 field; `with_answers`
  makes it pass with `source="user"`.
- `test_ports_runtime_checkable.py` — each Protocol is `runtime_checkable`.

## Contract change protocol (after Phase 0)

1. Issue: what you need and why the current contract doesn't serve it.
2. Consumers' folders comment.
3. One PR changes `latch/contracts/`, **every consumer**, and the fixtures; bumps
   `CONTRACT_VERSION` (minor for additive, major for breaking).
4. Append to `docs/INTERFACES.md`.

Prefer additive changes (new optional field with a default). A new optional field
never breaks anyone; a renamed field breaks everyone.
