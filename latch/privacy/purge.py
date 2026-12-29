"""Retention and purge. Signatures are frozen (Phase 0); privacy owns the internals.

Order matters: delete objects BEFORE rows, so a crash leaves a row pointing at nothing
(harmless, retried) rather than an orphaned object with no row (a leak).
"""

import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import and_, delete, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.config import Settings
from latch.contracts import AuditEvent
from latch.contracts.ports import ObjectStore
from latch.db import repo
from latch.db.audit import SqlAuditSink
from latch.db.models.core import Case, Document, DocumentStatus
from latch.db.session import transaction
from latch.privacy.retention import Cutoffs, cutoffs

log = logging.getLogger(__name__)

# Documents purged per tick (privacy.md). The tick is hourly, so a backlog drains steadily
# without one tick holding the worker for long.
PURGE_BATCH: Final = 100

SM = async_sessionmaker[AsyncSession]


def raw_prefix(case_id: UUID, document_id: UUID) -> str:
    """The object-store prefix of a document's original upload."""
    return f"raw/{case_id}/{document_id}"


def derived_prefix(document_id: UUID) -> str:
    """The object-store prefix of a document's painted page images."""
    return f"derived/{document_id}/"


async def purge_document(
    sm: SM,
    store: ObjectStore,
    document_id: UUID,
    *,
    reason: Literal["retention", "user_request"] = "user_request",
) -> None:
    """Delete a document's objects (raw/ and derived/) and rows; keep its audit trail.

    Idempotent: an unknown document_id is a no-op. Objects go first (see module docstring);
    the `purge` audit event is written last, so it records only a purge that happened.
    """
    doc = await repo.get_document(sm, document_id)
    if doc is None:
        return
    n = await store.delete_prefix(raw_prefix(doc.case_id, document_id))
    n += await store.delete_prefix(derived_prefix(document_id))
    await repo.delete_document_rows(sm, document_id)
    await SqlAuditSink(sm).record(
        AuditEvent(
            event_type="purge",
            document_id=document_id,
            payload={"reason": reason, "objects_deleted": n},
        )
    )
    log.info("purged document %s (%s, %d objects)", document_id, reason, n)


async def purge_due(s: Settings, sm: SM, store: ObjectStore) -> int:
    """Purge documents past `purge_derived_after`. Returns how many were purged.

    One hourly tick (`latch/jobs/runner.py`):
    1. purge up to PURGE_BATCH documents whose `purge_derived_after` has passed;
    2. delete the original upload of every recent document that is PROCESSED or has
       outlived `raw_retention_hours` (the bucket lifecycle is only a backstop);
    3. delete cases that have no documents and were last seen more than
       `derived_retention_days` ago.
    """
    return await purge_due_at(s, sm, store, now=datetime.now(UTC))


async def purge_due_at(s: Settings, sm: SM, store: ObjectStore, *, now: datetime) -> int:
    """`purge_due` at a given instant — the testable core."""
    cut = cutoffs(now, s.privacy)
    purged = 0
    for document_id in await due_documents(sm, cut, limit=PURGE_BATCH):
        await purge_document(sm, store, document_id, reason="retention")
        purged += 1
    raw_deleted = 0
    for case_id, document_id in await raw_candidates(sm, cut):
        raw_deleted += await store.delete_prefix(raw_prefix(case_id, document_id))
    cases = await delete_idle_cases(sm, cut)
    log.info(
        "purge tick: %d documents purged, %d raw objects deleted, %d idle cases deleted",
        purged,
        raw_deleted,
        cases,
    )
    return purged


async def due_documents(sm: SM, cut: Cutoffs, *, limit: int) -> Sequence[UUID]:
    """Ids of documents whose derived data is past its retention, oldest first."""
    async with transaction(sm) as s:
        rows = await s.scalars(
            select(Document.id)
            .where(Document.purge_derived_after < cut.now)
            .order_by(Document.purge_derived_after, Document.id)
            .limit(limit)
        )
        return list(rows)


async def raw_candidates(sm: SM, cut: Cutoffs) -> Sequence[tuple[UUID, UUID]]:
    """(case_id, document_id) of recent documents whose original upload should be gone."""
    async with transaction(sm) as s:
        rows = await s.execute(
            select(Document.case_id, Document.id).where(
                Document.created_at >= cut.raw_window_start,
                or_(
                    Document.status == DocumentStatus.PROCESSED,
                    Document.created_at < cut.raw_before,
                ),
            )
        )
        return [(r[0], r[1]) for r in rows]


async def delete_idle_cases(sm: SM, cut: Cutoffs) -> int:
    """Delete cases with no documents that were last seen before `idle_case_before`."""
    async with transaction(sm) as s:
        result = await s.execute(
            delete(Case).where(
                and_(
                    Case.last_seen_at < cut.idle_case_before,
                    ~exists().where(Document.case_id == Case.id),
                )
            )
        )
        return int(getattr(result, "rowcount", 0) or 0)


__all__ = [
    "PURGE_BATCH",
    "delete_idle_cases",
    "derived_prefix",
    "due_documents",
    "purge_document",
    "purge_due",
    "purge_due_at",
    "raw_candidates",
    "raw_prefix",
]
