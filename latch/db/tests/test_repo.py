"""Smoke tests for latch.db.repo (full coverage is task DB-2)."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import TypeAdapter
from sqlalchemy import func, select

from latch.contracts import (
    FIXTURES_DIR,
    AuditEvent,
    CreateDocumentRequest,
    LeaseExtraction,
    PageText,
)
from latch.db import repo
from latch.db.audit import SqlAuditSink
from latch.db.models import AuditEventRow, DocumentStatus
from latch.db.session import transaction

pytestmark = pytest.mark.db

REQ = CreateDocumentRequest(filename="a.pdf", content_type="application/pdf", size_bytes=10)


async def test_case_token_roundtrip(clean_db):
    case_id, token = await repo.create_case(clean_db)
    assert await repo.case_for_token(clean_db, token) == case_id
    assert await repo.case_for_token(clean_db, token + "x") is None


async def test_document_ownership(clean_db):
    case_a, _ = await repo.create_case(clean_db)
    case_b, _ = await repo.create_case(clean_db)
    doc = await repo.create_document(clean_db, case_a, REQ, datetime.now(UTC))
    assert doc.raw_key == f"raw/{case_a}/{doc.id}"
    assert doc.status is DocumentStatus.AWAITING_UPLOAD
    assert await repo.document_for_case(clean_db, doc.id, case_a) is not None
    assert await repo.document_for_case(clean_db, doc.id, case_b) is None


async def test_pages_and_extraction_roundtrip(clean_db):
    case_id, _ = await repo.create_case(clean_db)
    doc = await repo.create_document(clean_db, case_id, REQ, datetime.now(UTC))
    pages = TypeAdapter(list[PageText]).validate_json(
        (FIXTURES_DIR / "pages.json").read_text(encoding="utf-8")
    )
    await repo.save_pages(clean_db, doc.id, pages, ["derived/x/page-1.png"])
    await repo.save_pages(clean_db, doc.id, pages, ["derived/x/page-1.png"])  # upsert
    assert await repo.load_pages(clean_db, doc.id) == pages

    x = LeaseExtraction.model_validate_json(
        (FIXTURES_DIR / "extraction_ok.json").read_text(encoding="utf-8")
    ).model_copy(update={"document_id": doc.id})
    await repo.save_extraction(clean_db, x)
    await repo.save_extraction(clean_db, x)  # upsert
    assert await repo.load_extraction(clean_db, doc.id) == x


async def test_audit_rows_survive_document_purge(clean_db):
    case_id, _ = await repo.create_case(clean_db)
    doc = await repo.create_document(clean_db, case_id, REQ, datetime.now(UTC))
    await SqlAuditSink(clean_db).record(
        AuditEvent(
            event_type="purge",
            document_id=doc.id,
            payload={"reason": "user_request", "objects_deleted": 0},
        )
    )
    await repo.delete_document_rows(clean_db, doc.id)
    assert await repo.get_document(clean_db, doc.id) is None
    async with transaction(clean_db) as s:
        n = await s.scalar(
            select(func.count())
            .select_from(AuditEventRow)
            .where(AuditEventRow.document_id == doc.id)
        )
    assert n == 1


async def test_unknown_ids_are_none(clean_db):
    assert await repo.get_document(clean_db, uuid4()) is None
    assert await repo.load_pages(clean_db, uuid4()) is None
    assert await repo.load_extraction(clean_db, uuid4()) is None
