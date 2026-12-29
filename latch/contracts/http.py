"""The web <-> api contract. The api implements exactly these routes; web calls exactly these.

| Method & path                          | Body -> Response                                    |
|----------------------------------------|-----------------------------------------------------|
| POST   /v1/documents                   | CreateDocumentRequest -> 201 CreateDocumentResponse |
| POST   /v1/documents/{id}/checks       | StartCheckRequest -> 202 JobView                    |
| GET    /v1/jobs/{id}                   | -> 200 JobView                                      |
| GET    /v1/jobs/{id}/review            | -> 200 ReviewView (409 unless needs_input)          |
| POST   /v1/jobs/{id}/answers           | AnswersRequest -> 202 JobView                       |
| GET    /v1/reports/{determination_id}  | -> 200 Report                                       |
| DELETE /v1/documents/{id}              | -> 204                                              |
| GET    /healthz                        | -> 200 {"ok": true}                                 |

All non-2xx responses are ProblemDetail (application/problem+json). Every {id} route
returns 404 (never 403) when the resource isn't the caller's case.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from .extraction import BBox
from .types import FieldKind, FieldName, Locale

MAX_UPLOAD_BYTES: Final = 15 * 1024 * 1024
CASE_COOKIE: Final = "latch_case"  # httpOnly, Secure, SameSite=Lax
UploadContentType = Literal[
    "application/pdf",
    "image/jpeg",
    "image/png",
    "image/heic",
    # .docx; the worker converts it to PDF with Gotenberg (D28)
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
]


class CreateDocumentRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    filename: str = Field(max_length=200)
    content_type: UploadContentType
    size_bytes: int = Field(gt=0, le=MAX_UPLOAD_BYTES)


class PresignedUpload(BaseModel):
    model_config = ConfigDict(frozen=True)
    url: str
    method: Literal["PUT"] = "PUT"
    headers: dict[str, str]  # must be sent verbatim (Content-Type, etc.)
    expires_at: datetime


class CreateDocumentResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    document_id: UUID
    upload: PresignedUpload


class TimelineInput(BaseModel):
    model_config = ConfigDict(frozen=True)
    notice_date: date | None = None
    bond_paid_date: date | None = None
    increase_effective_date: date | None = None
    bond_lodged_date: date | None = None  # date on the renter's RTBA bond receipt


class StartCheckRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    timeline: TimelineInput = TimelineInput()
    locale: Locale = "en"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    NEEDS_INPUT = "needs_input"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Stage(StrEnum):
    RENDER = "render"
    REDACT = "redact"
    EXTRACT = "extract"
    GATE = "gate"
    CLASSIFY = "classify"
    RULES = "rules"
    REPORT = "report"
    DONE = "done"


class JobView(BaseModel):
    model_config = ConfigDict(frozen=True)
    job_id: UUID
    document_id: UUID
    status: JobStatus
    stage: Stage
    determination_id: UUID | None = None
    error_code: str | None = None  # stable: "unreadable_document", "not_a_lease", "internal"
    poll_after_ms: int = 1500


class ReviewField(BaseModel):
    model_config = ConfigDict(frozen=True)
    name: FieldName
    kind: FieldKind
    proposed_value: str | None
    confidence: float
    page_image_url: str | None  # presigned GET of the REDACTED page image
    bbox: BBox | None
    options: tuple[str, ...] | None = None  # enum choices


class ReviewView(BaseModel):
    model_config = ConfigDict(frozen=True)
    job_id: UUID
    fields: tuple[ReviewField, ...]


class AnswersRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    answers: dict[FieldName, str | None]  # canonical strings; server re-validates


class ProblemDetail(BaseModel):
    """RFC 9457, media type application/problem+json."""

    model_config = ConfigDict(frozen=True)
    type: str = "about:blank"
    title: str
    status: int
    code: str
    detail: str | None = None
