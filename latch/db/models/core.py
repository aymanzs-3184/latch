"""Partition `core`: cases, documents, pages, extractions, jobs, audit. Owner: db (bundle A)."""

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, ForeignKey, Identity, Index, LargeBinary, func, text
from sqlalchemy.orm import Mapped, mapped_column

from latch.contracts import JobStatus, Stage
from latch.db.base import Base, partition, pg_enum


class Case(Base):
    __tablename__ = "cases"
    __table_args__ = partition("core")
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)  # sha256(token)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())


class DocumentStatus(StrEnum):
    AWAITING_UPLOAD = "awaiting_upload"
    UPLOADED = "uploaded"
    PROCESSED = "processed"
    PURGED = "purged"


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = partition("core")
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    case_id: Mapped[UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    raw_key: Mapped[str]  # raw/<case>/<doc>  — lifecycle-expired
    content_type: Mapped[str]
    size_bytes: Mapped[int]
    sha256: Mapped[str | None]
    page_count: Mapped[int | None]
    status: Mapped[DocumentStatus] = mapped_column(pg_enum(DocumentStatus, "document_status"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    purge_derived_after: Mapped[datetime]  # set at creation from privacy settings


class DocumentPage(Base):  # REDACTED text only
    __tablename__ = "document_pages"
    __table_args__ = partition("core")
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    page: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str]  # pdf_text_layer | ocr
    text_redacted: Mapped[str]
    words: Mapped[dict[str, Any]]  # {"words": [...]} redacted Word list
    image_key: Mapped[str]  # derived/<doc>/page-<n>.png (painted)


class Extraction(Base):
    __tablename__ = "extractions"
    __table_args__ = partition("core")
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    payload: Mapped[dict[str, Any]]  # LeaseExtraction.model_dump(mode="json")
    model_id: Mapped[str]
    prompt_version: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = partition(
        "core",
        Index("ix_jobs_claimable", "run_after", postgresql_where=text("status = 'queued'")),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str]  # "check" | "purge"   (text, not enum: cheap to extend)
    status: Mapped[JobStatus] = mapped_column(pg_enum(JobStatus, "job_status"))
    stage: Mapped[Stage] = mapped_column(pg_enum(Stage, "job_stage"))
    attempts: Mapped[int] = mapped_column(default=0)
    run_after: Mapped[datetime] = mapped_column(server_default=func.now())
    locked_by: Mapped[str | None]
    heartbeat_at: Mapped[datetime | None]
    input: Mapped[dict[str, Any]]  # StartCheckRequest JSON (+ answers once given)
    determination_id: Mapped[UUID | None]
    error_code: Mapped[str | None]
    error_detail: Mapped[str | None]  # never contains document text
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class AuditEventRow(Base):
    """Written ONLY via latch.db.audit (privacy folder). Deliberately no FK to documents:
    purging a document must not delete its audit trail (the trail holds no PII)."""

    __tablename__ = "audit_events"
    __table_args__ = partition("core")
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    event_type: Mapped[str]
    document_id: Mapped[UUID] = mapped_column(index=True)
    job_id: Mapped[UUID | None]
    determination_id: Mapped[UUID | None]
    contract_version: Mapped[str]
    payload: Mapped[dict[str, Any]]
    payload_sha256: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
