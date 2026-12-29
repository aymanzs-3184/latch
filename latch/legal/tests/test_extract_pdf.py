"""P9.1 — the PDF fallback, bridging, and the DOCX parser fixes found on the way (P9.2).

Layout rules are tested on synthetic lines (no PDF needed); the slow test runs the real
v054 PDF against the v055 DOCX when `data/legal/raw` is on the machine.
"""

from __future__ import annotations

import io
from datetime import UTC, date, datetime
from pathlib import Path

import docx
import pytest
from lxml import etree  # type: ignore[import-untyped]  # no stubs

from latch.legal.extract_pdf import (
    Line,
    bridge,
    extract_sections_pdf,
    loose_key,
    page_lines,
    records_for,
    sections_from_lines,
)
from latch.legal.extract_sections import (
    SectionRecord,
    extract_sections,
    paragraph_text,
    suffix_duplicates,
)
from latch.legal.versions import VersionMeta, close_intervals

ROOT = Path(__file__).resolve().parents[3]
RAW = ROOT / "data" / "legal" / "raw"


def L(text: str, x0: float, top: float, page: int = 1, size: float = 12.0) -> Line:
    return Line(text, x0, top, page, size)


# ---- page_lines: what is kept ------------------------------------------------------------


def _word(text: str, x0: float, top: float, size: float = 12.0) -> dict[str, object]:
    return {"text": text, "x0": x0, "top": top, "size": size}


def test_page_lines_drops_headers_side_notes_watermark_and_page_numbers() -> None:
    words = [
        _word("Residential", 234, 95, 10),  # running header
        _word("S.", 85, 165, 8),  # left side note
        _word("amended", 463, 300, 8),  # right side note
        _word("t", 64, 200, 11.1),  # watermark letter
        _word("31", 164, 186),
        _word("What", 184, 186),
        _word("bond?", 300, 186.4),  # same line, a hair lower
        _word("26", 292, 728),  # page number
    ]
    assert [(ln.text, ln.x0) for ln in page_lines(words, 1)] == [("31 What bond?", 164.0)]


# ---- sections_from_lines ------------------------------------------------------------------


S31 = [
    L("Division 2—Bonds", 250, 160),
    L("31 What is the maximum bond?", 164, 186),
    L("(1) Subject to this Act, a person must not demand or", 190, 206),
    L("accept a bond the total of which exceeds—", 210, 219),
    L("(a) the amount of rent payable for one month; or", 216, 239),
    L("Penalty: 5 penalty units.", 210, 259),
    L("32 Application to increase maximum amount of", 164, 290),
    L("bond", 184, 304),
    L("A landlord who wishes to demand a bond may", 210, 324),
    L("apply to the Tribunal.", 210, 338),
]


def test_sections_paragraphs_and_the_penalty_label() -> None:
    s31, s32 = sections_from_lines(S31)
    assert (s31.section_id, s31.heading) == ("31", "What is the maximum bond?")
    assert s31.division == "Division 2—Bonds"  # context keeps the dash, as the DOCX path does
    assert s31.body.splitlines() == [
        "(1) Subject to this Act, a person must not demand or accept a bond the total of which "
        "exceeds-",
        "(a) the amount of rent payable for one month; or",
        "5 penalty units.",  # the DOCX never sees the "Penalty:" numbering label
    ]
    assert s32.heading == "Application to increase maximum amount of bond"
    assert s32.body == "A landlord who wishes to demand a bond may apply to the Tribunal."


def test_a_paragraph_continues_across_a_page_break_unless_it_ended() -> None:
    lines = [
        L("44 How much notice?", 164, 600),
        L("(1) A landlord must give a tenant at least 60", 190, 620, page=1),
        L("days notice of a proposed rent increase.", 210, 160, page=2),
        L("(2) The notice may only provide for one increase.", 190, 180, page=2),
        L("Each notice must be in writing.", 210, 160, page=3),  # previous ended: new paragraph
    ]
    [s44] = sections_from_lines(lines)
    assert s44.body.splitlines() == [
        "(1) A landlord must give a tenant at least 60 days notice of a proposed rent increase.",
        "(2) The notice may only provide for one increase.",
        "Each notice must be in writing.",
    ]


def test_a_wrapped_division_heading_is_context_not_body() -> None:
    lines = [
        L("Division 2—Application of Act to tenancy agreements and rooming", 142 + 40, 400),
        L("houses", 280, 413),
        L("5 Application of Act to assignees", 164, 440),
        L("This Act applies to assignees.", 210, 460),
        L("Part 2 of the Water Industry Act applies.", 210, 474),  # body, not a Part heading
    ]
    [s5] = sections_from_lines(lines)
    assert s5.division == ("Division 2—Application of Act to tenancy agreements and rooming houses")
    assert s5.body == "This Act applies to assignees. Part 2 of the Water Industry Act applies."


def test_parsing_stops_at_the_schedules_and_ignores_the_table_of_provisions() -> None:
    lines = [
        L("TABLE OF PROVISIONS", 229, 269),
        L("31 What is the maximum bond? 26", 150, 300, size=10),  # table of provisions
        L("31. What is the maximum bond?", 164, 186, page=2),  # 1998 style, with a full stop
        L("(1) A person must not demand too much.", 190, 206, page=2),
        L("SCHEDULES", 260, 160, page=3),
        L("1 General transitional provisions", 164, 200, page=3),
    ]
    [s31] = sections_from_lines(lines)
    assert (s31.section_id, s31.body) == ("31", "(1) A person must not demand too much.")


def test_a_repealed_section_is_absent() -> None:
    lines = [L("16 Repealed", 164, 186), L("* * * * *", 260, 206), L("17 Room", 164, 230),
             L("Text.", 210, 250)]  # fmt: skip
    assert [s.section_id for s in sections_from_lines(lines)] == ["17"]


# ---- bridging -----------------------------------------------------------------------------


def test_bridging_ignores_typesetting_but_not_words() -> None:
    docx_31 = SectionRecord("31", "What is the maximum bond?", "(1) A bond-\n5 penalty units.")
    pdf_same = SectionRecord(
        "31", "What is the maximum bond?", "(1) A bond— Penalty: 5 penalty units."
    )
    pdf_amended = SectionRecord("31", "What is the maximum bond?", "(1) A bond- 6 penalty units.")
    assert loose_key(docx_31) == loose_key(pdf_same)
    out, n = bridge([pdf_same], [docx_31])
    assert (n, out[0].body) == (1, docx_31.body)
    out, n = bridge([pdf_amended], [docx_31])
    assert (n, out[0].body) == (0, pdf_amended.body)


def _v(label: str, frm: date, suffix: str) -> VersionMeta:
    retrieved = datetime(2026, 10, 1, tzinfo=UTC)
    filename = f"rta1997vic/v{label}.{suffix}"
    return VersionMeta("rta1997vic", label, frm, None, "u", "d", "0" * 64, retrieved, filename)


def test_records_for_bridges_pdf_versions_back_from_the_first_docx() -> None:
    versions = close_intervals(
        [
            _v("053", date(2010, 1, 1), "pdf"),
            _v("054", date(2010, 8, 1), "pdf"),
            _v("055", date(2011, 1, 1), "docx"),
        ]
    )
    text = {
        "055": [SectionRecord("31", "Bond", "A bond-")],
        "054": [SectionRecord("31", "Bond", "A bond—")],
        "053": [SectionRecord("31", "Bond", "A  bond -")],  # typesetting only
    }
    out = records_for(versions, lambda v: text[v.version_label])
    assert {out[("rta1997vic", lbl)][0].body for lbl in ("053", "054", "055")} == {"A bond-"}


# ---- the DOCX parser (P9 fixes) -----------------------------------------------------------

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def test_paragraph_text_keeps_smart_tag_words() -> None:
    document = docx.Document()
    paragraph = document.add_paragraph("This Act binds the Crown in right of ")
    tag = etree.SubElement(paragraph._p, f"{{{W}}}smartTag")
    run = etree.SubElement(tag, f"{{{W}}}r")
    etree.SubElement(run, f"{{{W}}}t").text = "Victoria"
    paragraph.add_run(", but also elsewhere.")
    assert paragraph.text == "This Act binds the Crown in right of , but also elsewhere."
    assert paragraph_text(paragraph) == (
        "This Act binds the Crown in right of Victoria, but also elsewhere."
    )


def test_duplicate_section_numbers_are_suffixed_in_document_order() -> None:
    records = [SectionRecord("38I", "Heavy Vehicle", "a"), SectionRecord("38J", "x", "b"),
               SectionRecord("38I", "Marine Safety", "c")]  # fmt: skip
    assert [(r.section_id, r.heading) for r in suffix_duplicates("iola", records)] == [
        ("38I", "Heavy Vehicle"), ("38J", "x"), ("38I-2", "Marine Safety")]  # fmt: skip


def test_extract_sections_reads_a_smart_tag_inside_a_section(tmp_path: Path) -> None:
    document = docx.Document()
    styles = document.styles
    styles.add_style("Draft Heading 1", 1)
    document.add_paragraph("\t4\tAct binds the Crown", style="Draft Heading 1")
    body = document.add_paragraph("This Act binds the Crown in right of ")
    tag = etree.SubElement(body._p, f"{{{W}}}smartTag")
    run = etree.SubElement(tag, f"{{{W}}}r")
    etree.SubElement(run, f"{{{W}}}t").text = "Victoria"
    buffer = io.BytesIO()
    document.save(buffer)
    path = tmp_path / "act.docx"
    path.write_bytes(buffer.getvalue())
    [s4] = extract_sections(path)
    assert s4.body == "This Act binds the Crown in right of Victoria"


# ---- the real files (slow) ----------------------------------------------------------------


@pytest.mark.slow
def test_v054_pdf_agrees_with_v055_docx() -> None:
    """4½ months apart: almost every section is unchanged, so almost every one must bridge."""
    pdf, docx_path = RAW / "rta1997vic" / "v054.pdf", RAW / "rta1997vic" / "v055.docx"
    if not (pdf.is_file() and docx_path.is_file()):
        pytest.skip("data/legal/raw is not on this machine")
    from_pdf = extract_sections_pdf(pdf)
    from_docx = extract_sections(docx_path)
    common = {r.section_id for r in from_pdf} & {r.section_id for r in from_docx}
    assert len(common) >= 0.99 * len(from_docx)
    _, bridged = bridge(from_pdf, from_docx)
    assert bridged >= 0.98 * len(common), (bridged, len(common))
