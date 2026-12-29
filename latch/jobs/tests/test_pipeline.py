"""The stage machine end to end through drain(), with stubs and small fakes.

Covers the plan's test_pipeline_happy, test_pipeline_gate, test_pipeline_resume and
test_pipeline_errors.
"""

import dataclasses
import json
from collections.abc import Sequence
from typing import Any

import pytest
from sqlalchemy import text

from latch.config import Settings
from latch.contracts import (
    Clause,
    ClauseLabel,
    FieldName,
    JobStatus,
    Stage,
)
from latch.contracts.ports import ClauseClassifier
from latch.db import repo
from latch.db.session import transaction
from latch.jobs import queue
from latch.jobs.runner import drain
from latch.jobs.wiring import Deps

from .helpers import SM, FakeExtractor, MemoryStore, job_row, make_runnable_now, queue_check

pytestmark = pytest.mark.db


class FlakyClassifier:
    """Wraps the wired classifier; the first call raises (a crash mid-pipeline)."""

    def __init__(self, inner: ClauseClassifier) -> None:
        self.inner = inner
        self.model_id = inner.model_id
        self.calls = 0

    def classify(self, clauses: Sequence[Clause]) -> list[ClauseLabel]:
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("worker fell over")
        return self.inner.classify(clauses)


# Named like the real exceptions on purpose: jobs maps errors by class NAME.
class NotALease(Exception):
    pass


class VlmUnavailable(Exception):
    pass


async def _determination_payloads(sm: SM) -> list[str]:
    async with transaction(sm) as s:
        rows = await s.execute(text("SELECT payload::text FROM determinations"))
        return [r[0] for r in rows]


# --- happy path -----------------------------------------------------------------------


async def test_happy_path_succeeds_and_saves_everything(
    clean_db: SM, store: MemoryStore, settings: Settings, deps: Deps
):
    job_id = await queue_check(clean_db, store)
    assert await drain(settings, deps) == 1

    job = await job_row(clean_db, job_id)
    assert (job.status, job.stage, job.attempts) == (JobStatus.SUCCEEDED, Stage.DONE, 1)
    assert job.determination_id is not None
    assert await deps.determination_store.load(job.determination_id) is not None
    assert await repo.get_cached_report(clean_db, job.determination_id, "en") is not None
    # the painted page image went to derived/, the raw upload stayed under raw/
    assert any(k.startswith(f"derived/{job.document_id}/") for k in store.objects)


# --- GATE -----------------------------------------------------------------------------


async def test_gate_pauses_then_resumes_without_re_extracting(
    clean_db: SM, store: MemoryStore, settings: Settings, deps: Deps
):
    extractor = FakeExtractor("extraction_needs_input.json")  # bond_amount at 0.5
    deps = dataclasses.replace(deps, extractor=extractor)
    job_id = await queue_check(clean_db, store)

    await drain(settings, deps)
    job = await job_row(clean_db, job_id)
    assert (job.status, job.stage, job.locked_by) == (JobStatus.NEEDS_INPUT, Stage.GATE, None)

    # what the API does when the student answers
    assert await queue.submit_answers(clean_db, job_id, {"bond_amount": "3500.00"})
    await drain(settings, deps)

    job = await job_row(clean_db, job_id)
    assert job.status is JobStatus.SUCCEEDED
    assert extractor.calls == 1, "EXTRACT must not run again after the student answers"
    x = await repo.load_extraction(clean_db, job.document_id)
    assert x is not None
    bond = x.fields[FieldName.BOND_AMOUNT]
    assert (bond.value, bond.source) == ("3500.00", "user")


# --- resume after a crash -------------------------------------------------------------


async def test_crash_resumes_at_the_failed_stage_with_identical_output(
    clean_db: SM, store: MemoryStore, settings: Settings, deps: Deps
):
    # Reference run: no crash.
    await queue_check(clean_db, store)
    await drain(settings, dataclasses.replace(deps, extractor=FakeExtractor()))
    [reference] = await _determination_payloads(clean_db)

    # Same lease, but CLASSIFY crashes once.
    await repo.delete_document_rows(clean_db, (await _only_document(clean_db)))
    extractor = FakeExtractor()
    classifier = FlakyClassifier(deps.classifier)
    flaky = dataclasses.replace(deps, extractor=extractor, classifier=classifier)
    job_id = await queue_check(clean_db, store)

    await drain(settings, flaky)
    job = await job_row(clean_db, job_id)
    assert (job.status, job.stage) == (JobStatus.QUEUED, Stage.CLASSIFY)  # retry, with backoff

    await make_runnable_now(clean_db, job_id)
    await drain(settings, flaky)
    job = await job_row(clean_db, job_id)
    assert job.status is JobStatus.SUCCEEDED
    assert (extractor.calls, classifier.calls) == (1, 2), "only CLASSIFY ran twice"

    [resumed] = await _determination_payloads(clean_db)
    assert _without_ids(resumed) == _without_ids(reference)


async def _only_document(sm: SM):
    async with transaction(sm) as s:
        return (await s.execute(text("SELECT id FROM documents"))).scalar_one()


def _without_ids(payload: str) -> dict[str, Any]:
    d: dict[str, Any] = json.loads(payload)
    d.pop("document_id")
    return d


# --- errors ---------------------------------------------------------------------------


async def test_not_a_lease_fails_permanently_first_time(
    clean_db: SM, store: MemoryStore, settings: Settings, deps: Deps
):
    deps = dataclasses.replace(deps, extractor=FakeExtractor(raises=NotALease()))
    job_id = await queue_check(clean_db, store)
    await drain(settings, deps)

    job = await job_row(clean_db, job_id)
    assert (job.status, job.error_code, job.attempts) == (JobStatus.FAILED, "not_a_lease", 1)


async def test_model_outage_requeues_with_backoff(
    clean_db: SM, store: MemoryStore, settings: Settings, deps: Deps
):
    deps = dataclasses.replace(deps, extractor=FakeExtractor(raises=VlmUnavailable()))
    job_id = await queue_check(clean_db, store)
    await drain(settings, deps)

    job = await job_row(clean_db, job_id)
    assert (job.status, job.stage, job.error_code) == (JobStatus.QUEUED, Stage.EXTRACT, None)
    async with transaction(clean_db) as s:
        later = await s.execute(
            text("SELECT run_after > now() FROM jobs WHERE id = :id"), {"id": job_id}
        )
        assert later.scalar_one(), "the retry should wait (exponential backoff)"


async def test_unknown_error_fails_after_max_attempts_with_type_only(
    clean_db: SM, store: MemoryStore, settings: Settings, deps: Deps
):
    secret = "John Citizen, 1 Example St"
    deps = dataclasses.replace(deps, extractor=FakeExtractor(raises=KeyError(secret)))
    job_id = await queue_check(clean_db, store)
    for _ in range(settings.jobs.max_attempts):
        await make_runnable_now(clean_db, job_id)
        await drain(settings, deps)

    job = await job_row(clean_db, job_id)
    assert (job.status, job.error_code) == (JobStatus.FAILED, "internal")
    async with transaction(clean_db) as s:
        detail = await s.execute(
            text("SELECT error_detail FROM jobs WHERE id = :id"), {"id": job_id}
        )
        assert detail.scalar_one() == "KeyError"  # the type, never the message
