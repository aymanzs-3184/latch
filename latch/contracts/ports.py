"""One runtime_checkable Protocol per component. Factories in latch/<pkg>/__init__.py
return objects satisfying these; latch/jobs/wiring.py wires them together.

Every stub/real implementation class declares `IS_STUB: ClassVar[bool]` (True for stubs).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Literal, Protocol, runtime_checkable
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from .audit import AuditEvent
from .clause import Clause, ClauseLabel
from .determination import Citation, Determination, SectionText
from .extraction import BBox, DocumentRef, LeaseExtraction, PageText, RenderedDocument
from .http import PresignedUpload
from .report import Report
from .timeline import Timeline
from .types import Fact, Locale, Mode


@runtime_checkable
class ObjectStore(Protocol):
    def presign_put(
        self, key: str, content_type: str, size_bytes: int, expires_s: int = 600
    ) -> PresignedUpload: ...
    def presign_get(self, key: str, expires_s: int = 600) -> str: ...
    async def head(self, key: str) -> int | None: ...  # size in bytes, None if absent
    async def get_bytes(self, key: str) -> bytes: ...
    async def put_bytes(self, key: str, data: bytes, content_type: str) -> None: ...
    async def delete_prefix(self, prefix: str) -> int: ...  # number of objects deleted


@runtime_checkable
class TextLayerReader(Protocol):
    async def read(self, doc: DocumentRef, data: bytes) -> RenderedDocument: ...


class RedactionSpan(BaseModel):
    """NEVER holds the original text."""

    model_config = ConfigDict(frozen=True)
    kind: Literal["PERSON", "DOB", "PASSPORT", "VISA", "EMAIL", "PHONE", "ADDRESS"]
    placeholder: str  # "[PERSON_1]" — stable within one document
    page: int
    boxes: tuple[BBox, ...]  # word boxes covered, for painting images


class RedactionResult(BaseModel):
    model_config = ConfigDict(frozen=True)
    pages: tuple[PageText, ...]  # text with placeholders, words replaced
    spans: tuple[RedactionSpan, ...]


@runtime_checkable
class Redactor(Protocol):
    def redact(self, pages: Sequence[PageText]) -> RedactionResult: ...
    def paint(self, images_png: Sequence[bytes], result: RedactionResult) -> tuple[bytes, ...]: ...


@runtime_checkable
class Extractor(Protocol):
    model_id: str
    prompt_version: str

    async def extract(
        self, doc: DocumentRef, page_images_png: Sequence[bytes], pages: Sequence[PageText]
    ) -> LeaseExtraction: ...


@runtime_checkable
class Segmenter(Protocol):
    def segment(self, doc: DocumentRef, pages: Sequence[PageText]) -> list[Clause]: ...


@runtime_checkable
class ClauseClassifier(Protocol):
    model_id: str

    def classify(self, clauses: Sequence[Clause]) -> list[ClauseLabel]: ...  # CPU; use a thread


@runtime_checkable
class RuleEngine(Protocol):
    rule_pack_sha: str

    def determine(
        self,
        document_id: UUID,
        facts: Mapping[str, Fact],
        timeline: Timeline,
        labels: Sequence[ClauseLabel],
        *,
        mode: Mode = "production",
    ) -> Determination: ...


@runtime_checkable
class CitationResolver(Protocol):
    async def resolve(self, citation: Citation, on: date) -> SectionText | None: ...


class ReportContext(BaseModel):
    model_config = ConfigDict(frozen=True)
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
    async def save(
        self, document_id: UUID, clauses: Sequence[Clause], labels: Sequence[ClauseLabel]
    ) -> None: ...  # idempotent (upsert)
    async def load(self, document_id: UUID) -> tuple[list[Clause], list[ClauseLabel]]: ...


@runtime_checkable
class DeterminationStore(Protocol):
    async def save(self, job_id: UUID, d: Determination) -> UUID: ...  # idempotent per job_id
    async def load(self, determination_id: UUID) -> Determination | None: ...


# Phase 2 — shape reserved now so nobody invents a different one.
class RetrievalHit(BaseModel):
    model_config = ConfigDict(frozen=True)
    section: SectionText
    score: float
    lexical_rank: int | None
    dense_rank: int | None


@runtime_checkable
class Retriever(Protocol):
    async def search(self, query: str, on: date, k: int = 8) -> list[RetrievalHit]: ...
