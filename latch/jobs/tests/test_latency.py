"""J6 latency budget: p95 of the non-VLM stages < 10 s for a 6-page lease, on a laptop.

The plan says "with replayed cassettes". The VLM call is the one stage this budget leaves
out, so the extractor here is the fixture stub instead (same effect, no cassette needed).
Everything else that costs time runs for real: rendering + the PDF text layer, the Form 1
segmenter, the real rule pack, and every DB / object-store round trip.
Needs Postgres + MinIO (`make dev-up`).
"""

import dataclasses
import logging
import statistics
from datetime import UTC, datetime, timedelta

import pytest

from latch.config import Settings
from latch.config.core import CoreSettings
from latch.config.rules import RulesSettings
from latch.contracts import CreateDocumentRequest, StartCheckRequest
from latch.db import repo
from latch.extraction.segment import FormSegmenter
from latch.extraction.tests.pdfgen import Page, build_pdf
from latch.extraction.text_layer import TextLayer
from latch.jobs import queue
from latch.jobs.runner import drain
from latch.jobs.wiring import Deps, build_deps

pytestmark = [pytest.mark.db, pytest.mark.slow]

RUNS = 10
BUDGET_MS = 10_000
VLM_STAGES = {"extract"}


def six_page_lease() -> bytes:
    """Page 1 = the Form 1 items; pages 2-6 = 40 numbered standard terms each."""
    first = Page(
        lines=[
            "RESIDENTIAL RENTAL AGREEMENT - Form 1 (SYNTHETIC)",
            "Date of agreement: 01/03/2024",
            "1. Rental provider: [PERSON_1]",
            "2. Renter: [PERSON_2]",
            "3. Premises: Unit 4, 10 Fictional Road, Carlton VIC 3053",
            "4. Fixed term agreement. Start date: 15/03/2024 End date: 14/03/2025",
            "5. Rent: $2,686.67 per calendar month, payable in advance",
            "6. Bond: $3,500.00 to be lodged with the RTBA",
            "Additional terms",
            "A1. The renter must pay a $150.00 professional carpet cleaning fee.",
        ]
    )
    rest = [
        Page(
            lines=[
                f"{7 + (p - 2) * 40 + i}. The renter and rental provider agree to standard "
                f"term {i} on page {p}."
                for i in range(40)
            ]
        )
        for p in range(2, 7)
    ]
    return build_pdf([first, *rest])


@pytest.fixture
def settings(pg_url: str) -> Settings:
    return Settings(
        core=CoreSettings(env="test", database_url=pg_url), rules=RulesSettings(mode="real")
    )


@pytest.fixture
def deps(settings: Settings) -> Deps:
    # Real text layer and segmenter; the rest as wired (stub extractor, real rule pack).
    return dataclasses.replace(
        build_deps(settings), text_layer=TextLayer(settings.extraction), segmenter=FormSegmenter()
    )


async def _queue_one(sm, deps: Deps, pdf: bytes) -> None:
    case_id, _ = await repo.create_case(sm)
    req = CreateDocumentRequest(
        filename="lease.pdf", content_type="application/pdf", size_bytes=len(pdf)
    )
    doc = await repo.create_document(sm, case_id, req, datetime.now(UTC) + timedelta(days=1))
    await deps.store.put_bytes(doc.raw_key, pdf, "application/pdf")
    await queue.enqueue_check(sm, doc.id, StartCheckRequest(), datetime.now(UTC).date())


async def test_non_vlm_stages_p95_under_budget(clean_db, settings, deps, caplog):
    pdf = six_page_lease()
    caplog.set_level(logging.INFO, logger="latch.jobs.pipeline")
    for _ in range(RUNS):
        await _queue_one(clean_db, deps, pdf)
    assert await drain(settings, deps) == RUNS

    per_job: dict[str, int] = {}
    finished: set[str] = set()
    for r in caplog.records:
        if r.getMessage() == "stage done" and r.stage not in VLM_STAGES:
            per_job[r.job_id] = per_job.get(r.job_id, 0) + r.ms
            if r.stage == "report":
                finished.add(r.job_id)
    # a job that failed half-way would look fast; only count ones that got to the end
    assert len(finished) == RUNS, "every job should run through to REPORT"

    totals = sorted(per_job.values())
    p95 = statistics.quantiles(totals, n=20, method="inclusive")[-1]
    print(f"non-VLM stage totals (ms): {totals}; p95={p95:.0f}")  # noqa: T201 — shown with -s
    assert p95 < BUDGET_MS
