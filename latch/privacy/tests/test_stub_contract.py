"""Integration guarantee for the privacy ports. Keep passing with the real implementation.

Phase 3 (real redactor and strict audit schemas): the painter now decodes real PNGs, so the
pages are painted onto blank PNGs instead of the bytes b"png"; and the audit payloads are the
shapes the schemas allow (`{"reason": "t"}` is not a purge reason, and an unknown key is now
rejected before its length is even looked at).
"""

from typing import Any
from uuid import uuid4

import pytest
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select

from latch import privacy
from latch.config import Settings
from latch.contracts import FIXTURES_DIR, AuditEvent, PageText, RedactionResult
from latch.contracts.ports import AuditSink, Redactor
from latch.db.models import AuditEventRow
from latch.db.session import transaction
from latch.privacy.tests.helpers import white_png


def _pages() -> list[PageText]:
    raw = (FIXTURES_DIR / "pages.json").read_text(encoding="utf-8")
    return TypeAdapter(list[PageText]).validate_json(raw)


def test_redactor() -> None:
    r = privacy.build_redactor(Settings())
    assert isinstance(r, Redactor)
    pages = _pages()
    result = r.redact(pages)
    RedactionResult.model_validate(result.model_dump())
    assert len(result.pages) == len(pages)
    painted = r.paint([white_png() for _ in pages], result)
    assert len(painted) == len(pages)
    assert not getattr(r, "IS_STUB", False)


@pytest.mark.db
async def test_audit_sink_writes_row(clean_db: Any, settings: Settings) -> None:
    sink = privacy.build_audit_sink(settings, clean_db)
    assert isinstance(sink, AuditSink)
    doc = uuid4()
    await sink.record(
        AuditEvent(
            event_type="purge",
            document_id=doc,
            payload={"reason": "user_request", "objects_deleted": 0},
        )
    )
    async with transaction(clean_db) as s:
        rows = (await s.execute(select(AuditEventRow))).scalars().all()
    assert [r.document_id for r in rows] == [doc]
    assert len(rows[0].payload_sha256) == 64


@pytest.mark.db
async def test_audit_sink_refuses_long_strings(clean_db: Any, settings: Settings) -> None:
    sink = privacy.build_audit_sink(settings, clean_db)
    with pytest.raises(ValidationError, match="at most 64 characters"):
        await sink.record(
            AuditEvent(
                event_type="report",
                document_id=uuid4(),
                payload={"locale": "en", "verdict": "x" * 65, "items": 0},
            )
        )
