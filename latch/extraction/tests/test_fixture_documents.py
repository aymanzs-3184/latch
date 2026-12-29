"""The committed synthetic documents in tests/fixtures/ (see make_fixtures.py) through the
text layer, locate and the segmenter. The real-OCR tests run only where tesseract is installed.
"""

import json
import shutil
from pathlib import Path
from uuid import uuid4

import pytest

from latch.config.extraction import ExtractionSettings
from latch.contracts import (
    CORE_FIELDS,
    FIELD_KINDS,
    DocumentRef,
    FieldKind,
    FieldName,
    RenderedDocument,
)
from latch.extraction.locate import locate
from latch.extraction.segment import FormSegmenter
from latch.extraction.text_layer import TextLayer

FIXTURES = Path(__file__).parent / "fixtures"
EXPECTED = json.loads((FIXTURES / "expected.json").read_text(encoding="utf-8"))
LEASE = EXPECTED["lease_weekly_3page.pdf"]["fields"]
# The fixture lease states none of the lease facts (contract 1.5.0), only the core fields.
CHECKABLE = [n for n in CORE_FIELDS if FIELD_KINDS[n] in (FieldKind.MONEY, FieldKind.DATE)]


def _doc(ctype: str) -> DocumentRef:
    return DocumentRef(document_id=uuid4(), case_id=uuid4(), raw_key="raw/x", content_type=ctype)


def _tesseract() -> str | None:
    found = shutil.which("tesseract")
    win = Path("C:/Program Files/Tesseract-OCR/tesseract.exe")
    return found or (str(win) if win.is_file() else None)


async def _read(name: str, *, tesseract: str | None = None) -> RenderedDocument:
    ctype = "image/jpeg" if name.endswith(".jpg") else "application/pdf"
    s = ExtractionSettings(tesseract_cmd=tesseract) if tesseract else ExtractionSettings()
    reader = TextLayer(s)
    return await reader.read(_doc(ctype), (FIXTURES / name).read_bytes())


def test_fixtures_are_reproducible_from_the_script():
    """expected.json lists every file, and every file it lists exists."""
    files = {k for k in EXPECTED if not k.startswith("_")}
    on_disk = {p.name for p in FIXTURES.iterdir() if p.suffix in (".pdf", ".jpg")}
    assert files == on_disk


# --- the clean text PDF ---------------------------------------------------------------


async def test_clean_pdf_reads_every_page_from_the_text_layer():
    r = await _read("lease_weekly_3page.pdf")
    assert len(r.pages) == len(r.page_images_png) == 3
    assert all(p.source == "pdf_text_layer" for p in r.pages)


@pytest.mark.parametrize("name", CHECKABLE, ids=lambda n: n.value)
async def test_clean_pdf_every_value_is_found_in_the_text(name: FieldName):
    """Dates are printed day-first (1/7/2025): locate must still find the canonical value."""
    r = await _read("lease_weekly_3page.pdf")
    found, bbox = locate(name, LEASE[name.value], r.pages)
    assert found and bbox is not None and bbox.page == 1


async def test_clean_pdf_segments_into_items_and_additional_terms():
    r = await _read("lease_weekly_3page.pdf")
    clauses = FormSegmenter().segment(_doc("application/pdf"), r.pages)
    refs = [c.item_ref for c in clauses]
    assert refs == [str(n) for n in range(1, 12)] + [f"additional-{n}" for n in (1, 2, 3)]
    # the header and "Page n of 3" footer repeat on every page: never part of a clause
    assert not any("SYNTHETIC" in c.text or "Page 1 of 3" in c.text for c in clauses)
    rent = next(c for c in clauses if c.item_ref == "6")
    assert rent.text.endswith("the account the rental provider nominates.")
    assert [c.page for c in clauses if c.section == "additional_terms"] == [3, 3, 3]


# --- the scan and the photo -----------------------------------------------------------


async def test_scan_has_no_text_layer_so_every_page_goes_to_ocr(monkeypatch):
    # No OCR needed to know which path a page takes: stub tesseract out.
    monkeypatch.setattr(
        "latch.extraction.text_layer._ocr", lambda rgb, *, lang: ([], None), raising=True
    )
    r = await _read("lease_weekly_scan.pdf")
    assert [p.source for p in r.pages] == ["ocr", "ocr", "ocr"]


@pytest.mark.parametrize("name", ["lease_weekly_scan.pdf", "lease_weekly_photo.jpg"])
async def test_real_ocr_finds_the_money(name: str):
    """Runs the real tesseract binary when installed; skipped otherwise (e.g. in CI)."""
    cmd = _tesseract()
    if cmd is None:
        pytest.skip("tesseract not installed")
    r = await _read(name, tesseract=cmd)
    assert r.pages[0].source == "ocr"
    for field in (FieldName.RENT_AMOUNT, FieldName.BOND_AMOUNT):
        found, _ = locate(field, LEASE[field.value], r.pages)
        assert found, (name, field, r.pages[0].text)


async def test_real_ocr_scan_segments_like_the_clean_pdf():
    """Regression (2026-10-05): OCR lines on the tilted scan were cut up and interleaved,
    so item 1 swallowed items 2-11 and the additional terms came out scrambled."""
    cmd = _tesseract()
    if cmd is None:
        pytest.skip("tesseract not installed")
    r = await _read("lease_weekly_scan.pdf", tesseract=cmd)
    clauses = FormSegmenter().segment(_doc("application/pdf"), r.pages)
    refs = [c.item_ref for c in clauses]
    assert refs == [str(n) for n in range(1, 12)] + [f"additional-{n}" for n in (1, 2, 3)]
    a1 = next(c for c in clauses if c.item_ref == "additional-1")
    assert a1.text.startswith("The renter must pay for professional carpet steam cleaning")
