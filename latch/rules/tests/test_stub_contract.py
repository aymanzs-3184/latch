"""Integration guarantee for the rules ports. Keep passing with the real implementation."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from latch import rules
from latch.config import Settings
from latch.contracts import (
    FIXTURES_DIR,
    CreateDocumentRequest,
    Determination,
    JobStatus,
    LeaseExtraction,
    Stage,
    Timeline,
)
from latch.contracts.ports import DeterminationStore, RuleEngine
from latch.db import repo
from latch.db.models import Job
from latch.db.session import transaction

TIMELINE = Timeline.model_validate_json((FIXTURES_DIR / "timeline.json").read_text())


def test_engine():
    engine = rules.build_engine(Settings())
    assert isinstance(engine, RuleEngine)
    x = LeaseExtraction.model_validate_json((FIXTURES_DIR / "extraction_ok.json").read_text())
    doc_id = uuid4()
    d = engine.determine(doc_id, x.facts(0.85), TIMELINE, [], mode="production")
    Determination.model_validate(d.model_dump())
    assert d.document_id == doc_id
    assert d.rule_pack_sha == engine.rule_pack_sha


def test_engine_is_deterministic():
    engine = rules.build_engine(Settings())
    doc_id = uuid4()
    a = engine.determine(doc_id, {}, TIMELINE, [])
    b = engine.determine(doc_id, {}, TIMELINE, [])
    assert a.model_dump_json() == b.model_dump_json()


@pytest.mark.db
async def test_determination_store_idempotent_per_job(clean_db):
    store = rules.build_determination_store(clean_db)
    assert isinstance(store, DeterminationStore)

    case_id, _ = await repo.create_case(clean_db)
    req = CreateDocumentRequest(filename="a.pdf", content_type="application/pdf", size_bytes=1)
    doc = await repo.create_document(clean_db, case_id, req, datetime.now(UTC))
    job = Job(
        document_id=doc.id,
        kind="check",
        status=JobStatus.RUNNING,
        stage=Stage.RULES,
        input={},
    )
    async with transaction(clean_db) as s:
        s.add(job)

    d = Determination.model_validate_json(
        (FIXTURES_DIR / "determination_breach.json").read_text()
    ).model_copy(update={"document_id": doc.id})
    first = await store.save(job.id, d)
    again = await store.save(job.id, d)
    assert first == again
    assert await store.load(first) == d
    assert await store.load(uuid4()) is None
