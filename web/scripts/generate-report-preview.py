"""Generate sample reports through C's composer; all citation evidence is synthetic.

Run with Python after installing the project's base dependencies. This is a preview
of the proposed verification display, not proof of legal ingestion or contract 1.1.
"""

import asyncio
import json
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import TypeAdapter

from latch.config import Settings
from latch.contracts import (
    FIXTURES_DIR, Citation, Clause, ClauseLabel, Determination, LeaseExtraction,
    ReportContext, SectionText,
)
from latch.report import build_composer


class DemoCitation(Citation):
    verification: Literal["machine_verified"] = "machine_verified"


class DemoResolver:
    async def resolve(self, citation: Citation, on: date) -> SectionText | None:
        return SectionText.model_validate({
            "act_id": citation.act_id, "section_id": citation.section_id,
            "version_no": citation.act_version, "heading": "Demonstration only",
            "body": "Synthetic placeholder text for the citation display. This is not legislation.",
            "valid_from": "2021-03-29", "valid_to": None, "text_sha": "a" * 64,
        })


async def main() -> None:
    def load(name: str) -> str:
        return (FIXTURES_DIR / name).read_text(encoding="utf-8")
    d = Determination.model_validate_json(load("determination_breach.json"))
    citation = DemoCitation.model_validate({"section_id": "31", "act_version": 98,
                                          "pending_review": False})
    d = d.model_copy(update={
        "results": (d.results[0].model_copy(update={"citation": citation}),),
        "flags": (d.flags[0].model_copy(update={"citation": citation}), *d.flags[1:]),
    })
    ctx = ReportContext(determination=d,
        clauses=tuple(TypeAdapter(list[Clause]).validate_json(load("clauses.json"))),
        labels=tuple(TypeAdapter(list[ClauseLabel]).validate_json(load("labels.json"))),
        extraction=LeaseExtraction.model_validate_json(load("extraction_ok.json")))
    target = Path(__file__).resolve().parents[1] / "src/mocks/fixtures"
    target.mkdir(parents=True, exist_ok=True)
    composer = build_composer(Settings(), DemoResolver())
    report = await composer.compose(ctx, "en")
    (target / "report_en.json").write_text(report.model_dump_json(indent=2) + "\n",
                                            encoding="utf-8")
    (target / "provenance.json").write_text(json.dumps({
        "source": "contracts/fixtures/determination_breach.json (evaluation mode)",
        "citation": "synthetic local fake of proposed verification field",
        "legal_evidence": False, "website_language": "en",
    }, indent=2) + "\n", encoding="utf-8")
    print("Generated the English sample report; synthetic citation evidence only.")


if __name__ == "__main__":
    asyncio.run(main())
