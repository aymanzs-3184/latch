"""P4 — retention and purge: objects before rows, idempotent, audit survives.

The ordering tests run without Postgres: they replace the repo and the sink with
recorders, so the *sequence* of calls is the thing under test. The `db` tests check the real
queries and that the audit row outlives the document.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from latch.config import Settings
from latch.config.privacy import PrivacySettings
from latch.contracts import AuditEvent, CreateDocumentRequest, PresignedUpload
from latch.db import repo
from latch.db.audit import validate_payload
from latch.db.models import AuditEventRow
from latch.db.models.core import Case, Document, DocumentStatus
from latch.db.session import transaction
from latch.privacy import purge
from latch.privacy.retention import cutoffs, purge_derived_after, raw_expires_at

NOW = datetime(2026, 10, 3, 12, 0, tzinfo=UTC)


class FakeStore:
    def __init__(self, calls: list[str], objects: dict[str, int] | None = None) -> None:
        self.calls = calls
        self.objects = objects or {}

    async def delete_prefix(self, prefix: str) -> int:
        self.calls.append(f"store.delete_prefix:{prefix}")
        return self.objects.pop(prefix, 0)

    # The rest of ports.ObjectStore; purge never calls them.
    def presign_put(
        self, key: str, content_type: str, size_bytes: int, expires_s: int = 600
    ) -> PresignedUpload:
        raise NotImplementedError

    def presign_get(self, key: str, expires_s: int = 600) -> str:
        raise NotImplementedError

    async def head(self, key: str) -> int | None:
        raise NotImplementedError

    async def get_bytes(self, key: str) -> bytes:
        raise NotImplementedError

    async def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        raise NotImplementedError


@pytest.fixture
def recorded(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[list[str], list[AuditEvent], dict[UUID, Any]]:
    calls: list[str] = []
    events: list[AuditEvent] = []
    docs: dict[UUID, Any] = {}

    async def get_document(sm: object, document_id: UUID) -> object:
        calls.append("repo.get_document")
        return docs.get(document_id)

    async def delete_document_rows(sm: object, document_id: UUID) -> None:
        calls.append("repo.delete_document_rows")
        docs.pop(document_id, None)

    class Sink:
        def __init__(self, sm: object) -> None: ...

        async def record(self, event: AuditEvent) -> None:
            calls.append("audit.record")
            events.append(event)

    monkeypatch.setattr(repo, "get_document", get_document)
    monkeypatch.setattr(repo, "delete_document_rows", delete_document_rows)
    monkeypatch.setattr(purge, "SqlAuditSink", Sink)
    return calls, events, docs


class TestPurgeDocument:
    async def test_objects_are_deleted_before_rows_and_audited_last(
        self, recorded: tuple[list[str], list[AuditEvent], dict[UUID, Any]]
    ) -> None:
        calls, events, docs = recorded
        case_id, doc_id = uuid4(), uuid4()
        docs[doc_id] = SimpleNamespace(case_id=case_id)
        store = FakeStore(calls, {f"raw/{case_id}/{doc_id}": 1, f"derived/{doc_id}/": 2})
        await purge.purge_document(None, store, doc_id, reason="retention")  # type: ignore[arg-type]  # sm is unused by the fakes
        assert calls == [
            "repo.get_document",
            f"store.delete_prefix:raw/{case_id}/{doc_id}",
            f"store.delete_prefix:derived/{doc_id}/",
            "repo.delete_document_rows",
            "audit.record",
        ]
        (event,) = events
        assert event.event_type == "purge" and event.document_id == doc_id
        assert event.payload == {"reason": "retention", "objects_deleted": 3}

    async def test_an_unknown_document_is_a_no_op(
        self, recorded: tuple[list[str], list[AuditEvent], dict[UUID, Any]]
    ) -> None:
        calls, events, _docs = recorded
        await purge.purge_document(None, FakeStore(calls), uuid4())  # type: ignore[arg-type]  # sm is unused by the fakes
        assert calls == ["repo.get_document"]
        assert events == []

    async def test_purging_twice_is_idempotent(
        self, recorded: tuple[list[str], list[AuditEvent], dict[UUID, Any]]
    ) -> None:
        calls, events, docs = recorded
        doc_id = uuid4()
        docs[doc_id] = SimpleNamespace(case_id=uuid4())
        await purge.purge_document(None, FakeStore(calls), doc_id)  # type: ignore[arg-type]  # sm is unused by the fakes
        await purge.purge_document(None, FakeStore(calls), doc_id)  # type: ignore[arg-type]  # sm is unused by the fakes
        assert len(events) == 1

    async def test_the_purge_event_passes_the_strict_audit_schema(self) -> None:
        event = AuditEvent(
            event_type="purge",
            document_id=uuid4(),
            payload={"reason": "user_request", "objects_deleted": 0},
        )
        validate_payload(event)


class TestPurgeDue:
    async def test_one_tick_purges_due_documents_then_raw_uploads_then_idle_cases(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        order: list[str] = []
        due = [uuid4(), uuid4()]
        raw = [(uuid4(), uuid4())]

        async def due_documents(sm: object, cut: object, *, limit: int) -> list[UUID]:
            assert limit == purge.PURGE_BATCH
            return due

        async def raw_candidates(sm: object, cut: object) -> list[tuple[UUID, UUID]]:
            return raw

        async def delete_idle_cases(sm: object, cut: object) -> int:
            order.append("cases")
            return 0

        async def purge_document(
            sm: object, store: object, document_id: UUID, *, reason: str
        ) -> None:
            assert reason == "retention"
            order.append(f"purge:{document_id}")

        monkeypatch.setattr(purge, "due_documents", due_documents)
        monkeypatch.setattr(purge, "raw_candidates", raw_candidates)
        monkeypatch.setattr(purge, "delete_idle_cases", delete_idle_cases)
        monkeypatch.setattr(purge, "purge_document", purge_document)
        store = FakeStore(order)
        n = await purge.purge_due_at(Settings(), None, store, now=NOW)  # type: ignore[arg-type]  # sm is unused by the fakes
        assert n == 2
        assert order == [
            f"purge:{due[0]}",
            f"purge:{due[1]}",
            f"store.delete_prefix:raw/{raw[0][0]}/{raw[0][1]}",
            "cases",
        ]


class TestRetention:
    def test_deadlines_follow_the_settings(self) -> None:
        s = PrivacySettings(raw_retention_hours=24, derived_retention_days=30)
        assert purge_derived_after(NOW, s) == NOW + timedelta(days=30)
        assert raw_expires_at(NOW, s) == NOW + timedelta(hours=24)

    def test_cutoffs(self) -> None:
        cut = cutoffs(NOW, PrivacySettings())
        assert cut.raw_before == NOW - timedelta(hours=24)
        assert cut.raw_window_start == NOW - timedelta(hours=48)
        assert cut.idle_case_before == NOW - timedelta(days=30)

    def test_a_naive_now_is_refused(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            cutoffs(NOW.replace(tzinfo=None), PrivacySettings())


# ---- against Postgres ----------------------------------------------------------------

REQ = CreateDocumentRequest(filename="lease.pdf", content_type="application/pdf", size_bytes=10)


async def _doc(sm: Any, *, created: datetime, purge_after: datetime, status: DocumentStatus) -> Any:
    case_id, _ = await repo.create_case(sm)
    doc = await repo.create_document(sm, case_id, REQ, purge_after)
    async with transaction(sm) as s:
        row = await s.get(Document, doc.id)
        assert row is not None
        row.created_at = created
        row.status = status
    return doc


@pytest.mark.db
class TestQueries:
    async def test_due_documents_are_the_ones_past_retention(self, clean_db: Any) -> None:
        due = await _doc(
            clean_db,
            created=NOW - timedelta(days=31),
            purge_after=NOW - timedelta(days=1),
            status=DocumentStatus.PROCESSED,
        )
        await _doc(
            clean_db,
            created=NOW,
            purge_after=NOW + timedelta(days=30),
            status=DocumentStatus.PROCESSED,
        )
        ids = await purge.due_documents(clean_db, cutoffs(NOW, PrivacySettings()), limit=100)
        assert list(ids) == [due.id]

    async def test_raw_candidates_are_processed_or_expired_recent_documents(
        self, clean_db: Any
    ) -> None:
        later = NOW + timedelta(days=30)
        processed = await _doc(
            clean_db,
            created=NOW - timedelta(hours=1),
            purge_after=later,
            status=DocumentStatus.PROCESSED,
        )
        in_flight = await _doc(
            clean_db,
            created=NOW - timedelta(hours=1),
            purge_after=later,
            status=DocumentStatus.UPLOADED,
        )
        expired = await _doc(
            clean_db,
            created=NOW - timedelta(hours=30),
            purge_after=later,
            status=DocumentStatus.UPLOADED,
        )
        found = {
            d for _c, d in await purge.raw_candidates(clean_db, cutoffs(NOW, PrivacySettings()))
        }
        assert processed.id in found and expired.id in found
        assert in_flight.id not in found

    async def test_audit_rows_survive_a_purge(self, clean_db: Any) -> None:
        doc = await _doc(clean_db, created=NOW, purge_after=NOW, status=DocumentStatus.PROCESSED)
        calls: list[str] = []
        await purge.purge_document(clean_db, FakeStore(calls), doc.id, reason="retention")
        assert await repo.get_document(clean_db, doc.id) is None
        async with transaction(clean_db) as s:
            n = await s.scalar(
                select(func.count())
                .select_from(AuditEventRow)
                .where(AuditEventRow.document_id == doc.id)
            )
        assert n == 1

    async def test_idle_empty_cases_are_deleted(self, clean_db: Any) -> None:
        case_id, _ = await repo.create_case(clean_db)
        async with transaction(clean_db) as s:
            row = await s.get(Case, case_id)
            assert row is not None
            row.last_seen_at = NOW - timedelta(days=31)
        assert await purge.delete_idle_cases(clean_db, cutoffs(NOW, PrivacySettings())) == 1
