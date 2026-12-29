import json

import pytest
from pydantic import TypeAdapter

from latch.contracts import (
    FIXTURES_DIR,
    Clause,
    ClauseLabel,
    Determination,
    LeaseExtraction,
    PageText,
    Report,
    Timeline,
)

FIXTURES = {
    "pages.json": list[PageText],
    "extraction_ok.json": LeaseExtraction,
    "extraction_needs_input.json": LeaseExtraction,
    "clauses.json": list[Clause],
    "labels.json": list[ClauseLabel],
    "determination_breach.json": Determination,
    "determination_clean.json": Determination,
    "report_en.json": Report,
    "timeline.json": Timeline,
}


def test_every_json_fixture_is_covered():
    on_disk = {p.name for p in FIXTURES_DIR.glob("*.json")}
    assert on_disk == set(FIXTURES)


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_fixture_roundtrips(name: str):
    ta: TypeAdapter[object] = TypeAdapter(FIXTURES[name])
    raw = (FIXTURES_DIR / name).read_text(encoding="utf-8")
    first = ta.validate_json(raw)
    again = ta.validate_json(ta.dump_json(first))
    assert again == first
    # Canonical on disk: re-serialising gives the same JSON document.
    assert json.loads(ta.dump_json(first)) == json.loads(raw)


def test_lease_sample_pdf_exists():
    data = (FIXTURES_DIR / "lease_sample.pdf").read_bytes()
    assert data.startswith(b"%PDF-")
    assert data.rstrip().endswith(b"%%EOF")


def test_fixtures_tell_one_story():
    x = LeaseExtraction.model_validate_json((FIXTURES_DIR / "extraction_ok.json").read_text())
    d = Determination.model_validate_json((FIXTURES_DIR / "determination_breach.json").read_text())
    r = Report.model_validate_json((FIXTURES_DIR / "report_en.json").read_text())
    assert x.document_id == d.document_id == r.document_id
    assert {i.flag_id for i in r.items} == {f.flag_id for f in d.flags}
