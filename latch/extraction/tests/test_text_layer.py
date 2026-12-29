import io
import shutil
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np
import pytesseract  # type: ignore[import-untyped]  # ships no type information
import pytest
from PIL import Image
from pydantic import TypeAdapter

from latch.config.extraction import ExtractionSettings
from latch.contracts import FIXTURES_DIR, DocumentRef, FieldName, PageText
from latch.extraction.locate import locate
from latch.extraction.render import render
from latch.extraction.tests.pdfgen import LEASE_LINES, Field, Line, Page, build_pdf
from latch.extraction.text_layer import TextLayer, _skew_angle


def _doc(ctype: str = "application/pdf") -> DocumentRef:
    return DocumentRef(document_id=uuid4(), case_id=uuid4(), raw_key="raw/x", content_type=ctype)


def _png(w: int = 200, h: int = 100) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), "white").save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def reader() -> TextLayer:
    return TextLayer(ExtractionSettings(render_dpi=72))


@pytest.fixture
def fake_ocr(monkeypatch):
    """Tesseract isn't installed in CI: script image_to_data instead."""
    calls = []

    def image_to_data(img, lang, config, output_type):
        calls.append(img.shape)
        return {
            "text": ["", "Rent:", "$620.00", "per", "week", "noise"],
            "conf": [-1, 91, 88, 95, 90, -1],
            "left": [0, 10, 60, 130, 160, 0],
            "top": [0, 10, 10, 10, 10, 50],
            "width": [0, 45, 65, 25, 35, 10],
            "height": [0, 12, 12, 12, 12, 10],
            "block_num": [0, 1, 1, 1, 1, 2],
            "par_num": [0, 1, 1, 1, 1, 1],
            "line_num": [0, 1, 1, 1, 1, 1],
        }

    monkeypatch.setattr(pytesseract, "image_to_data", image_to_data)
    return calls


async def test_text_pdf_matches_golden_pages(reader):
    r = await reader.read(_doc(), (FIXTURES_DIR / "lease_sample.pdf").read_bytes())
    golden = TypeAdapter(list[PageText]).validate_json((FIXTURES_DIR / "pages.json").read_text())
    assert len(r.pages) == len(r.page_images_png) == 1
    assert r.pages[0].source == "pdf_text_layer"
    assert r.pages[0].text == golden[0].text
    assert " ".join(w.text for w in r.pages[0].words) == " ".join(r.pages[0].text.split())


async def test_words_normalised_and_ordered(reader):
    r = await reader.read(_doc(), build_pdf([Page(LEASE_LINES)]))
    words = r.pages[0].words
    assert all(0 <= w.x0 <= w.x1 <= 1 and 0 <= w.y0 <= w.y1 <= 1 for w in words)
    assert r.pages[0].text.splitlines() == LEASE_LINES


async def test_fillable_form_values_are_read(reader):
    """Unflattened Form 1: the typed value exists only in the widget annotation."""
    page = Page(
        [*LEASE_LINES[:4], "5. Rent: $ per calendar month"],
        [Field("rent", "2,686.67", (100, 720, 200, 734))],
    )
    r = await reader.read(_doc(), build_pdf([page]))
    assert "2,686.67" in r.pages[0].text
    found, bbox = locate(FieldName.RENT_AMOUNT, "2686.67", r.pages)
    assert found and bbox is not None
    assert bbox.x0 == pytest.approx(100 / 595, abs=0.01)
    assert bbox.y0 == pytest.approx((842 - 734) / 842, abs=0.01)


# --- layout hints for the segmenter ---------------------------------------------------


async def test_bold_font_marks_words_bold(reader):
    page = Page([*LEASE_LINES, Line("SC2 Funds before key collection", bold=True)])
    r = await reader.read(_doc(), build_pdf([page]))
    by_text = {w.text: w for w in r.pages[0].words}
    assert by_text["SC2"].bold and by_text["collection"].bold
    assert not by_text["Rent:"].bold


async def test_untagged_pdf_has_no_paragraphs(reader):
    r = await reader.read(_doc(), build_pdf([Page(LEASE_LINES)]))
    assert all(w.paragraph is None for w in r.pages[0].words)


async def test_tagged_pdf_gives_each_paragraph_its_own_id(reader):
    """A converted .docx: single-spaced lines, but each is its own Word paragraph."""
    p = (("doc", "Document"),)
    page = Page(
        [
            Line("Rent: $600 per week, payable six weeks in advance", tags=(*p, ("p1", "P"))),
            Line("Bond: $2,400", tags=(*p, ("p2", "P"))),
            Line("The renter must pay for professional", tags=(*p, ("p3", "P"))),
            Line("cleaning when the tenancy ends.", tags=(*p, ("p3", "P"), ("s1", "Span"))),
        ]
    )
    r = await reader.read(_doc(), build_pdf([page]))
    para = {w.text: w.paragraph for w in r.pages[0].words}
    assert None not in para.values()
    assert para["Rent:"] == para["advance"] != para["Bond:"]
    assert para["Bond:"] != para["professional"]
    assert para["professional"] == para["cleaning"]  # a Span sits inside its paragraph


async def test_paragraph_id_is_the_same_across_pages(reader):
    p1 = (("doc", "Document"), ("p1", "P"))
    p2 = (("doc", "Document"), ("p2", "P"))
    pages = [
        Page([*LEASE_LINES, Line("The renter must keep the premises", tags=p1)]),
        Page([Line("reasonably clean.", tags=p1), Line("Bond: $2,400", tags=p2), *LEASE_LINES]),
    ]
    r = await reader.read(_doc(), build_pdf(pages))
    first = {w.text: w.paragraph for w in r.pages[0].words}
    second = {w.text: w.paragraph for w in r.pages[1].words}
    assert first["premises"] is not None
    assert first["premises"] == second["reasonably"] != second["Bond:"]


async def test_list_number_and_its_text_share_a_paragraph(reader):
    li = (("l", "L"), ("li1", "LI"))
    page = Page(
        [
            *LEASE_LINES,
            Line("1.", tags=(*li, ("lbl1", "Lbl"))),
            Line("The renter must not keep pets.", tags=(*li, ("body1", "LBody"), ("p1", "P"))),
            Line("2.", tags=(("l", "L"), ("li2", "LI"), ("lbl2", "Lbl"))),
        ]
    )
    r = await reader.read(_doc(), build_pdf([page]))
    para = {w.text: w.paragraph for w in r.pages[0].words}
    assert para["1."] == para["pets."] != para["2."]


async def test_scanned_pdf_page_goes_to_ocr(reader, fake_ocr):
    r = await reader.read(_doc(), build_pdf([Page(LEASE_LINES), Page(["p. 2"])]))
    assert [p.source for p in r.pages] == ["pdf_text_layer", "ocr"]
    ocr = r.pages[1]
    assert ocr.text == "Rent: $620.00 per week"  # conf < 0 dropped
    assert ocr.ocr_mean_conf == pytest.approx(91.0)
    assert len(fake_ocr) == 1


async def test_photo_goes_to_ocr_with_boxes_in_image_coords(reader, fake_ocr):
    r = await reader.read(_doc("image/png"), _png(200, 100))
    (p,) = r.pages
    assert p.source == "ocr"
    rent = p.words[1]
    assert (rent.x0, rent.y0, rent.x1, rent.y1) == pytest.approx((0.3, 0.1, 0.625, 0.22))


async def test_ocr_keeps_tesseracts_lines_on_a_tilted_page(reader, monkeypatch):
    """Regression (2026-10-05 live scan run): on a tilted scan, words on one printed line
    sit at different heights. Re-grouping them by top edge cut lines into pieces and
    interleaved them, which scrambled the clauses. Tesseract's own line numbers are kept."""

    def image_to_data(img, lang, config, output_type):
        # Two printed lines, each drifting 15 px down across the page (h=100: 15%!)
        return {
            "text": ["1.", "Rent:", "$620", "2.", "Bond:", "$3,000"],
            "conf": [90] * 6,
            "left": [10, 40, 90, 10, 40, 90],
            "top": [10, 18, 25, 40, 48, 55],
            "width": [20, 40, 50, 20, 40, 60],
            "height": [10] * 6,
            "block_num": [1] * 6,
            "par_num": [1] * 6,
            "line_num": [1, 1, 1, 2, 2, 2],
        }

    monkeypatch.setattr(pytesseract, "image_to_data", image_to_data)
    r = await reader.read(_doc("image/png"), _png(200, 100))
    (p,) = r.pages
    assert p.text == "1. Rent: $620\n2. Bond: $3,000"
    assert [w.text for w in p.words] == ["1.", "Rent:", "$620", "2.", "Bond:", "$3,000"]


async def test_missing_tesseract_degrades_to_empty_page(reader, monkeypatch):
    def boom(*a, **kw):
        raise pytesseract.TesseractNotFoundError()

    monkeypatch.setattr(pytesseract, "image_to_data", boom)
    r = await reader.read(_doc("image/png"), _png())
    assert r.pages[0].source == "ocr"
    assert r.pages[0].words == ()


def _lines_image(angle: float) -> np.ndarray:
    img = np.full((600, 800), 255, np.uint8)
    for y in range(100, 500, 40):
        cv2.line(img, (100, y), (700, y), 0, 6)
    m = cv2.getRotationMatrix2D((400, 300), angle, 1.0)
    return cv2.warpAffine(img, m, (800, 600), borderValue=255)


@pytest.mark.parametrize("angle", [-6.0, -2.0, 0.0, 3.0, 8.0])
def test_skew_angle_undoes_rotation(angle):
    img = _lines_image(angle)
    est = _skew_angle(img)
    fixed = cv2.warpAffine(img, cv2.getRotationMatrix2D((400, 300), est, 1.0), (800, 600),
                           borderValue=255)  # fmt: skip
    assert abs(_skew_angle(fixed)) < 0.5


def _tesseract() -> str | None:
    found = shutil.which("tesseract")
    win = Path("C:/Program Files/Tesseract-OCR/tesseract.exe")
    return found or (str(win) if win.is_file() else None)


async def test_real_ocr_on_photo_finds_values():
    """Runs the real tesseract binary when installed; skipped otherwise (e.g. in CI)."""
    cmd = _tesseract()
    if cmd is None:
        pytest.skip("tesseract not installed")
    reader = TextLayer(ExtractionSettings(tesseract_cmd=cmd))
    photo = render(build_pdf([Page(LEASE_LINES)]), "application/pdf", dpi=200).images_png[0]
    r = await reader.read(_doc("image/png"), photo)
    (p,) = r.pages
    assert p.source == "ocr" and p.ocr_mean_conf is not None and p.ocr_mean_conf > 80
    for name, value in [
        (FieldName.RENT_AMOUNT, "2686.67"),
        (FieldName.BOND_AMOUNT, "3500.00"),
        (FieldName.AGREEMENT_DATE, "2024-03-01"),
        (FieldName.START_DATE, "2024-03-15"),
    ]:
        found, bbox = locate(name, value, r.pages)
        assert found and bbox is not None, (name, p.text)
