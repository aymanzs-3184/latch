"""Integration guarantee for the classifier ports. Keep passing with the real implementation."""

from datetime import UTC, datetime

import pytest
from pydantic import TypeAdapter

from latch import classifier
from latch.config import Settings
from latch.contracts import (
    FIXTURES_DIR,
    Clause,
    ClauseLabel,
    ConcernCode,
    CreateDocumentRequest,
    Outcome,
    Risk,
)
from latch.contracts.ports import ClauseClassifier, ClauseStore
from latch.db import repo


def _clauses() -> list[Clause]:
    raw = (FIXTURES_DIR / "clauses.json").read_text(encoding="utf-8")
    return TypeAdapter(list[Clause]).validate_json(raw)


def _labels() -> list[ClauseLabel]:
    raw = (FIXTURES_DIR / "labels.json").read_text(encoding="utf-8")
    return TypeAdapter(list[ClauseLabel]).validate_json(raw)


def test_classifier():
    c = classifier.build_classifier(Settings())
    assert isinstance(c, ClauseClassifier)
    clauses = _clauses()
    labels = c.classify(clauses)
    assert [lb.clause_id for lb in labels] == [cl.clause_id for cl in clauses]
    for lb in labels:
        ClauseLabel.model_validate(lb.model_dump())
        assert abs(sum(lb.category_scores.values()) - 1.0) < 1e-6


def test_classifier_never_emits_breach_vocabulary():
    # Risk has no BREACH member: a sensor can only say ok/review.
    labels = classifier.build_classifier(Settings()).classify(_clauses())
    assert all(lb.risk.value != Outcome.BREACH.value for lb in labels)


@pytest.mark.db
async def test_clause_store_roundtrip_and_idempotent(clean_db, settings):
    store = classifier.build_clause_store(clean_db)
    assert isinstance(store, ClauseStore)
    case_id, _ = await repo.create_case(clean_db)
    req = CreateDocumentRequest(filename="a.pdf", content_type="application/pdf", size_bytes=1)
    doc = await repo.create_document(clean_db, case_id, req, datetime.now(UTC))
    clauses = [c.model_copy(update={"document_id": doc.id}) for c in _clauses()]
    labels = _labels()
    await store.save(doc.id, clauses, labels)
    await store.save(doc.id, clauses, labels)  # idempotent
    got_c, got_l = await store.load(doc.id)
    assert got_c == clauses
    assert sorted(got_l, key=lambda x: x.clause_id) == sorted(labels, key=lambda x: x.clause_id)


@pytest.mark.db
async def test_clause_store_keeps_a_labels_concern(clean_db, settings):
    """1.4.0: the concern survives a save/load, and a re-save can change it."""
    store = classifier.build_clause_store(clean_db)
    case_id, _ = await repo.create_case(clean_db)
    req = CreateDocumentRequest(filename="a.pdf", content_type="application/pdf", size_bytes=1)
    doc = await repo.create_document(clean_db, case_id, req, datetime.now(UTC))
    clauses = [c.model_copy(update={"document_id": doc.id}) for c in _clauses()]
    labels = _labels()
    review = next(lb for lb in labels if lb.risk is Risk.REVIEW)
    others = [lb for lb in labels if lb.clause_id != review.clause_id]

    for concern in (ConcernCode.ADVANCE_RENT, ConcernCode.EXIT_CLEANING, None):
        labelled = review.model_copy(update={"concern": concern})
        await store.save(doc.id, clauses, [*others, labelled])
        _, got = await store.load(doc.id)
        assert next(lb for lb in got if lb.clause_id == review.clause_id).concern is concern
