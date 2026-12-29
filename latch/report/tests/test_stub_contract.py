"""Integration guarantee for the report port. Keep passing with the real implementation."""

from datetime import date

from pydantic import TypeAdapter

from latch import report
from latch.config import Settings
from latch.contracts import (
    FIXTURES_DIR,
    Citation,
    Clause,
    ClauseLabel,
    Determination,
    LeaseExtraction,
    Report,
    ReportContext,
    SectionText,
)
from latch.contracts.ports import ReportComposer


class FakeCitations:
    """Local fake: report never imports latch.legal (import-linter independence contract)."""

    async def resolve(self, citation: Citation, on: date) -> SectionText | None:
        return None


def _ctx() -> ReportContext:
    def load(name: str) -> str:
        return (FIXTURES_DIR / name).read_text(encoding="utf-8")

    return ReportContext(
        determination=Determination.model_validate_json(load("determination_breach.json")),
        clauses=tuple(TypeAdapter(list[Clause]).validate_json(load("clauses.json"))),
        labels=tuple(TypeAdapter(list[ClauseLabel]).validate_json(load("labels.json"))),
        extraction=LeaseExtraction.model_validate_json(load("extraction_ok.json")),
    )


async def test_composer():
    s = Settings()
    composer = report.build_composer(s, FakeCitations())
    assert isinstance(composer, ReportComposer)
    ctx = _ctx()
    r = await composer.compose(ctx, "en")
    Report.model_validate(r.model_dump())
    assert r.document_id == ctx.determination.document_id
    assert r.locale == "en"
    assert r.not_checked, "a report must always say what it did not check"
    assert r.disclaimer
