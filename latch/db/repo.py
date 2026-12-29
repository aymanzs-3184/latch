"""Core queries (bundle A). Every function opens its own transaction.

Tokens: secrets.token_urlsafe(32), stored as sha256(token). The raw token only ever
exists in the cookie.
"""

import hashlib
import secrets
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.contracts import CreateDocumentRequest, LeaseExtraction, PageText, Word
from latch.db.models import (
    Case,
    DeterminationRow,
    Document,
    DocumentPage,
    DocumentStatus,
    Extraction,
    Job,
    ReportCache,
)
from latch.db.session import transaction

SM = async_sessionmaker[AsyncSession]


def _hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


# --- cases -------------------------------------------------------------------------------


async def create_case(sm: SM) -> tuple[UUID, str]:
    """Create a case. Returns (case_id, raw token); only the hash is stored."""
    token = secrets.token_urlsafe(32)
    case = Case(id=uuid4(), token_hash=_hash_token(token))
    async with transaction(sm) as s:
        s.add(case)
    return case.id, token


async def case_for_token(sm: SM, token: str) -> UUID | None:
    """Look up a case by raw cookie token (hash lookup, so timing does not leak the token)."""
    async with transaction(sm) as s:
        row = await s.execute(
            update(Case)
            .where(Case.token_hash == _hash_token(token))
            .values(last_seen_at=func.now())
            .returning(Case.id)
        )
        return row.scalar_one_or_none()


# --- documents ---------------------------------------------------------------------------


async def create_document(
    sm: SM,
    case_id: UUID,
    req: CreateDocumentRequest,
    purge_after: datetime,
    *,
    document_id: UUID | None = None,
) -> Document:
    """Insert a document awaiting upload. raw_key = raw/<case>/<doc>."""
    doc_id = document_id or uuid4()
    doc = Document(
        id=doc_id,
        case_id=case_id,
        raw_key=f"raw/{case_id}/{doc_id}",
        content_type=req.content_type,
        size_bytes=req.size_bytes,
        sha256=None,
        page_count=None,
        status=DocumentStatus.AWAITING_UPLOAD,
        purge_derived_after=purge_after,
    )
    async with transaction(sm) as s:
        s.add(doc)
    return doc


async def document_for_case(sm: SM, document_id: UUID, case_id: UUID) -> Document | None:
    async with transaction(sm) as s:
        return (
            await s.execute(
                select(Document).where(Document.id == document_id, Document.case_id == case_id)
            )
        ).scalar_one_or_none()


async def get_document(sm: SM, document_id: UUID) -> Document | None:
    """Internal use only (worker, purge) — no ownership check."""
    async with transaction(sm) as s:
        return await s.get(Document, document_id)


async def set_document_meta(
    sm: SM,
    document_id: UUID,
    *,
    sha256: str | None = None,
    page_count: int | None = None,
    status: DocumentStatus | None = None,
) -> None:
    values: dict[str, Any] = {
        k: v
        for k, v in {"sha256": sha256, "page_count": page_count, "status": status}.items()
        if v is not None
    }
    if not values:
        return
    async with transaction(sm) as s:
        await s.execute(update(Document).where(Document.id == document_id).values(**values))


async def claim_for_check(sm: SM, document_id: UUID) -> bool:
    """awaiting_upload -> uploaded, atomically. True only for the one caller that flipped it,
    so a double-click (or two racing requests) can't queue the same document twice."""
    async with transaction(sm) as s:
        row = await s.execute(
            update(Document)
            .where(
                Document.id == document_id,
                Document.status == DocumentStatus.AWAITING_UPLOAD,
            )
            .values(status=DocumentStatus.UPLOADED)
            .returning(Document.id)
        )
        return row.scalar_one_or_none() is not None


async def save_pages(
    sm: SM, document_id: UUID, pages: Sequence[PageText], image_keys: Sequence[str]
) -> None:
    """Upsert REDACTED pages. image_keys[i] is the painted PNG for pages[i]."""
    if len(pages) != len(image_keys):
        raise ValueError("pages and image_keys differ in length")
    rows = [
        {
            "document_id": document_id,
            "page": p.page,
            "source": p.source,
            "text_redacted": p.text,
            "words": {"words": [w.model_dump(mode="json") for w in p.words]},
            "image_key": k,
        }
        for p, k in zip(pages, image_keys, strict=True)
    ]
    if not rows:
        return
    stmt = insert(DocumentPage).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=[DocumentPage.document_id, DocumentPage.page],
        set_={c: stmt.excluded[c] for c in ("source", "text_redacted", "words", "image_key")},
    )
    async with transaction(sm) as s:
        await s.execute(stmt)


async def load_pages(sm: SM, document_id: UUID) -> list[PageText] | None:
    async with transaction(sm) as s:
        rows = (
            await s.execute(
                select(DocumentPage)
                .where(DocumentPage.document_id == document_id)
                .order_by(DocumentPage.page)
            )
        ).scalars()
        pages = [
            PageText(
                page=r.page,
                source=r.source,
                text=r.text_redacted,
                words=tuple(Word.model_validate(w) for w in r.words.get("words", [])),
            )
            for r in rows
        ]
    return pages or None


# --- extractions -------------------------------------------------------------------------


async def save_extraction(sm: SM, x: LeaseExtraction) -> None:
    """Upsert keyed by document_id."""
    stmt = insert(Extraction).values(
        document_id=x.document_id,
        payload=x.model_dump(mode="json"),
        model_id=x.model_id,
        prompt_version=x.prompt_version,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[Extraction.document_id],
        set_={c: stmt.excluded[c] for c in ("payload", "model_id", "prompt_version")},
    )
    async with transaction(sm) as s:
        await s.execute(stmt)


async def load_extraction(sm: SM, document_id: UUID) -> LeaseExtraction | None:
    async with transaction(sm) as s:
        row = await s.get(Extraction, document_id)
        return None if row is None else LeaseExtraction.model_validate(row.payload)


# --- ownership lookups used by the API ---------------------------------------------------


async def job_for_case(sm: SM, job_id: UUID, case_id: UUID) -> Job | None:
    async with transaction(sm) as s:
        return (
            await s.execute(
                select(Job)
                .join(Document, Document.id == Job.document_id)
                .where(Job.id == job_id, Document.case_id == case_id)
            )
        ).scalar_one_or_none()


async def determination_for_case(
    sm: SM, determination_id: UUID, case_id: UUID
) -> DeterminationRow | None:
    async with transaction(sm) as s:
        return (
            await s.execute(
                select(DeterminationRow)
                .join(Document, Document.id == DeterminationRow.document_id)
                .where(DeterminationRow.id == determination_id, Document.case_id == case_id)
            )
        ).scalar_one_or_none()


# --- report cache ------------------------------------------------------------------------


async def get_cached_report(sm: SM, determination_id: UUID, locale: str) -> dict[str, Any] | None:
    async with transaction(sm) as s:
        row = await s.get(ReportCache, (determination_id, locale))
        return None if row is None else row.payload


async def put_cached_report(
    sm: SM, determination_id: UUID, locale: str, payload: dict[str, Any]
) -> None:
    stmt = insert(ReportCache).values(
        determination_id=determination_id, locale=locale, payload=payload
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[ReportCache.determination_id, ReportCache.locale],
        set_={"payload": stmt.excluded.payload},
    )
    async with transaction(sm) as s:
        await s.execute(stmt)


# --- purge -------------------------------------------------------------------------------


async def delete_document_rows(sm: SM, document_id: UUID) -> None:
    """Delete the document; FKs cascade to every derived row. audit_events survive."""
    async with transaction(sm) as s:
        await s.execute(delete(Document).where(Document.id == document_id))
