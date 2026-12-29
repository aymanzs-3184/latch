"""Shared helpers for the jobs tests: an in-memory object store and job set-up.

The store fake means these tests need Postgres only (tests/integration covers MinIO).
"""

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.contracts import (
    FIXTURES_DIR,
    CreateDocumentRequest,
    DocumentRef,
    LeaseExtraction,
    PageText,
    PresignedUpload,
    StartCheckRequest,
    TimelineInput,
)
from latch.db import repo
from latch.db.session import transaction
from latch.jobs import queue
from latch.jobs.queue import JobRecord

SM = async_sessionmaker[AsyncSession]
SAMPLE_PDF = (FIXTURES_DIR / "lease_sample.pdf").read_bytes()
ASSESSED_ON = date(2026, 10, 5)


class MemoryStore:
    """ObjectStore port backed by a dict."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def presign_put(
        self, key: str, content_type: str, size_bytes: int, expires_s: int = 600
    ) -> PresignedUpload:
        expires = datetime.now(UTC) + timedelta(seconds=expires_s)
        return PresignedUpload(url=f"mem://{key}", headers={}, expires_at=expires)

    def presign_get(self, key: str, expires_s: int = 600) -> str:
        return f"mem://{key}"

    async def head(self, key: str) -> int | None:
        data = self.objects.get(key)
        return None if data is None else len(data)

    async def get_bytes(self, key: str) -> bytes:
        return self.objects[key]

    async def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = data

    async def delete_prefix(self, prefix: str) -> int:
        doomed = [k for k in self.objects if k.startswith(prefix)]
        for k in doomed:
            del self.objects[k]
        return len(doomed)


async def queue_check(
    sm: SM, store: MemoryStore, *, pdf: bytes = SAMPLE_PDF, timeline: TimelineInput | None = None
) -> UUID:
    """Create a case + document, 'upload' the file, queue a check. Returns the job id."""
    case_id, _ = await repo.create_case(sm)
    req = CreateDocumentRequest(
        filename="lease.pdf", content_type="application/pdf", size_bytes=len(pdf)
    )
    doc = await repo.create_document(sm, case_id, req, datetime.now(UTC) + timedelta(days=1))
    await store.put_bytes(doc.raw_key, pdf, "application/pdf")
    check = StartCheckRequest(timeline=timeline or TimelineInput())
    return await queue.enqueue_check(sm, doc.id, check, ASSESSED_ON)


async def job_row(sm: SM, job_id: UUID) -> JobRecord:
    job = await queue.get_job(sm, job_id)
    assert job is not None
    return job


async def make_runnable_now(sm: SM, job_id: UUID) -> None:
    """Skip a retry's backoff so the next drain() picks the job up."""
    async with transaction(sm) as s:
        await s.execute(text("UPDATE jobs SET run_after = now() WHERE id = :id"), {"id": job_id})


def _fixture_extraction(name: str) -> LeaseExtraction:
    return LeaseExtraction.model_validate_json((FIXTURES_DIR / name).read_text())


class FakeExtractor:
    """Returns a fixture extraction (or raises), and counts calls."""

    def __init__(
        self,
        fixture: str = "extraction_ok.json",
        raises: Exception | None = None,
        x: LeaseExtraction | None = None,  # a hand-built extraction instead of a fixture
    ) -> None:
        self.x = x or _fixture_extraction(fixture)
        self.model_id = self.x.model_id
        self.prompt_version = self.x.prompt_version
        self.raises = raises
        self.calls = 0

    async def extract(
        self, doc: DocumentRef, page_images_png: Sequence[bytes], pages: Sequence[PageText]
    ) -> LeaseExtraction:
        self.calls += 1
        if self.raises is not None:
            raise self.raises
        return self.x.model_copy(update={"document_id": doc.document_id})
