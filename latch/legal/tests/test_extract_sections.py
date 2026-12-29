"""L3 — DOCX -> SectionRecord.

Fixtures are tiny synthetic DOCX files built in-test with python-docx, using the real
style names observed in the published files (`docs/DATA.md`). The styles the Act uses
("Draft Heading 1", "Side Note", …) don't exist in python-docx's default template, so
`_para` writes the style name onto the paragraph's XML directly — which is exactly what
`extract_sections` reads.
"""

from __future__ import annotations

from pathlib import Path

import docx
import pytest
from docx.document import Document
from docx.enum.style import WD_STYLE_TYPE

from latch.legal.extract_sections import (
    SectionRecord,
    extract_sections,
    flatten_table,
    section_shas,
)


def _para(document: Document, text: str, style: str) -> None:
    """Append a paragraph whose style *name* is `style`, as the published files have.

    The Act's styles ("Draft Heading 1", "Side Note", …) aren't in python-docx's default
    template, so each one is registered on first use. Pointing a paragraph at a styleId
    that the document doesn't define is not enough: `paragraph.style.name` would fall back
    to Normal and the parser would see nothing.
    """
    if style not in (s.name for s in document.styles):
        document.styles.add_style(style, WD_STYLE_TYPE.PARAGRAPH)
    paragraph = document.add_paragraph(text)
    paragraph.style = document.styles[style]


def build(tmp_path: Path, blocks: list[tuple[str, str]], name: str = "t.docx") -> Path:
    """Write a DOCX from (style, text) pairs and return its path."""
    document = docx.Document()
    for style, text in blocks:
        _para(document, text, style)
    path = tmp_path / name
    document.save(str(path))
    return path


SECTION = "Draft Heading 1"
SUB = "Draft Heading 2"
PARA = "Draft Heading 3"
BODY = "Body Section (Sub)"
NOTE = "Side Note"
PART = "Heading - PART"
DIVISION = "Heading - DIVISION"


class TestHeadings:
    def test_reads_a_tab_separated_heading(self, tmp_path):
        """The real files store headings as '\\t31\\tWhat is the maximum bond?'."""
        path = build(
            tmp_path,
            [
                (SECTION, "\t31\tWhat is the maximum bond?"),
                (SUB, "(1) Subject to this Act, a person must not demand a bond."),
            ],
        )
        [section] = extract_sections(path)
        assert section.section_id == "31"
        assert section.heading == "What is the maximum bond?"
        assert section.body == "(1) Subject to this Act, a person must not demand a bond."

    def test_space_separated_fallback(self, tmp_path):
        """Older/other instruments may not use tabs."""
        path = build(tmp_path, [(SECTION, "44  Rent increases"), (BODY, "text")])
        [section] = extract_sections(path)
        assert (section.section_id, section.heading) == ("44", "Rent increases")

    @pytest.mark.parametrize("section_id", ["31", "44A", "91ZZA", "3B", "405"])
    def test_section_id_shapes(self, section_id, tmp_path):
        path = build(tmp_path, [(SECTION, f"\t{section_id}\tHeading"), (BODY, "b")])
        assert extract_sections(path)[0].section_id == section_id

    def test_several_sections_in_order(self, tmp_path):
        path = build(
            tmp_path,
            [
                (SECTION, "\t31\tMaximum bond"),
                (BODY, "bond text"),
                (SECTION, "\t44\tRent increases"),
                (BODY, "rent text"),
            ],
        )
        sections = extract_sections(path)
        assert [s.section_id for s in sections] == ["31", "44"]
        assert sections[0].body == "bond text"


class TestWhatIsDropped:
    def test_side_notes_are_dropped(self, tmp_path):
        """Amendment history changes when a NEIGHBOUR is amended; it must not be hashed."""
        path = build(
            tmp_path,
            [
                (SECTION, "\t31\tMaximum bond"),
                (NOTE, "S. 31 amended by No. 45/2018 s. 23."),
                (SUB, "(1) the real text"),
            ],
        )
        [section] = extract_sections(path)
        assert "45/2018" not in section.body
        assert section.body == "(1) the real text"

    def test_a_side_note_change_does_not_change_the_sha(self, tmp_path):
        """The property that makes intervals meaningful."""
        first = build(
            tmp_path,
            [
                (SECTION, "\t31\tMaximum bond"),
                (NOTE, "S. 31 amended by No. 45/2018 s. 23."),
                (SUB, "(1) the real text"),
            ],
            "a.docx",
        )
        second = build(
            tmp_path,
            [
                (SECTION, "\t31\tMaximum bond"),
                (NOTE, "S. 31 amended by No. 45/2018 s. 23, No. 9/2025 s. 4."),
                (SUB, "(1) the real text"),
            ],
            "b.docx",
        )
        assert extract_sections(first)[0].text_sha == extract_sections(second)[0].text_sha

    def test_table_of_provisions_is_skipped(self, tmp_path):
        path = build(
            tmp_path,
            [
                ("toc 1", "Part 1-Preliminary 1"),
                ("toc 3", "31 Maximum bond 12"),
                (PART, "Part 1-Preliminary"),
                (SECTION, "\t31\tMaximum bond"),
                (BODY, "real text"),
            ],
        )
        [section] = extract_sections(path)
        assert section.body == "real text"

    def test_stops_at_the_endnotes(self, tmp_path):
        path = build(
            tmp_path,
            [
                (SECTION, "\t31\tMaximum bond"),
                (BODY, "real text"),
                (PART, "Endnotes"),
                (SECTION, "\t1\tGeneral information"),
                (BODY, "amendment history"),
            ],
        )
        assert [s.section_id for s in extract_sections(path)] == ["31"]

    def test_stops_at_the_schedules(self, tmp_path):
        """Schedule clauses are also 'Draft Heading 1' and restart at 1."""
        path = build(
            tmp_path,
            [
                (SECTION, "\t31\tMaximum bond"),
                (BODY, "real text"),
                (PART, "Schedules"),
                (SECTION, "\t1\tGeneral transitional provisions"),
                (BODY, "schedule text"),
            ],
        )
        assert [s.section_id for s in extract_sections(path)] == ["31"]

    def test_stops_at_a_numbered_schedule(self, tmp_path):
        """The Regulations have no bare 'Schedules' divider."""
        path = build(
            tmp_path,
            [
                (SECTION, "\t17\tAmount of rent"),
                (BODY, "the prescribed amount is $900."),
                (PART, "Schedule 1-Forms"),
                (SECTION, "\t1\tForm 1"),
                (BODY, "form text"),
            ],
        )
        assert [s.section_id for s in extract_sections(path)] == ["17"]

    def test_stops_at_the_2011_era_schedule_style(self, tmp_path):
        path = build(
            tmp_path,
            [
                (SECTION, "\t31\tMaximum bond"),
                (BODY, "real text"),
                ("Heading - SCHEDULE", "SCHEDULES"),
                (SECTION, "\t1\tGeneral transitional provisions"),
                (BODY, "schedule text"),
            ],
        )
        assert [s.section_id for s in extract_sections(path)] == ["31"]

    def test_part_headings_become_context_not_sections(self, tmp_path):
        path = build(
            tmp_path,
            [
                (PART, "Part 2-Residential rental agreements"),
                (DIVISION, "Division 2-Bonds"),
                (SECTION, "\t31\tMaximum bond"),
                (BODY, "text"),
            ],
        )
        [section] = extract_sections(path)
        assert section.part == "Part 2-Residential rental agreements"
        assert section.division == "Division 2-Bonds"
        assert section.section_id == "31"

    def test_a_new_part_resets_the_division(self, tmp_path):
        """The first section of Part 3 is not still in the last Division of Part 2.
        `rulegen` excludes whole Parts, so a stale Division would mislabel it."""
        path = build(
            tmp_path,
            [
                (PART, "Part 2-Residential rental agreements"),
                (DIVISION, "Division 2-Bonds"),
                (SECTION, "\t31\tMaximum bond"),
                (BODY, "text"),
                (PART, "Part 3-Rooming houses"),
                (SECTION, "\t92\tRooming house bond"),
                (BODY, "text"),
            ],
        )
        bond, rooming = extract_sections(path)
        assert (bond.part, bond.division) == (
            "Part 2-Residential rental agreements",
            "Division 2-Bonds",
        )
        assert (rooming.part, rooming.division) == ("Part 3-Rooming houses", "")


class TestRepealedSections:
    def test_a_starred_section_is_absent(self, tmp_path):
        """'* * * * *' is what a repeal leaves behind; the section no longer exists."""
        path = build(
            tmp_path,
            [
                (SECTION, "\t31\tMaximum bond"),
                (BODY, "live text"),
                (SECTION, "\t32\tOld provision"),
                ("Stars", "* * * * *"),
            ],
        )
        assert [s.section_id for s in extract_sections(path)] == ["31"]

    def test_a_section_saying_only_repealed_is_absent(self, tmp_path):
        path = build(
            tmp_path,
            [
                (SECTION, "\t32\tOld provision"),
                (BODY, "Repealed"),
            ],
        )
        assert extract_sections(path) == []

    def test_a_section_mentioning_repealed_in_real_text_survives(self, tmp_path):
        path = build(
            tmp_path,
            [
                (SECTION, "\t32\tTransitional"),
                (BODY, "The repealed provision continues to apply to agreements made before."),
            ],
        )
        assert len(extract_sections(path)) == 1


class TestBody:
    def test_subsections_are_one_per_line(self, tmp_path):
        path = build(
            tmp_path,
            [
                (SECTION, "\t44\tRent increases"),
                (SUB, "(1) first subsection"),
                (PARA, "(a) a paragraph"),
                (SUB, "(2) second subsection"),
            ],
        )
        [section] = extract_sections(path)
        assert section.body.splitlines() == [
            "(1) first subsection",
            "(a) a paragraph",
            "(2) second subsection",
        ]

    def test_penalties_and_notes_are_kept(self, tmp_path):
        path = build(
            tmp_path,
            [
                (SECTION, "\t34\tOne bond"),
                (SUB, "(1) A person must not demand a bond."),
                ("Draft Penalty 2", "Penalty: 60 penalty units."),
            ],
        )
        assert "Penalty: 60 penalty units." in extract_sections(path)[0].body

    def test_blank_paragraphs_do_not_create_blank_lines(self, tmp_path):
        path = build(
            tmp_path,
            [
                (SECTION, "\t31\tMaximum bond"),
                (SUB, "(1) first"),
                ("Normal", ""),
                ("Normal", "   "),
                (SUB, "(2) second"),
            ],
        )
        assert extract_sections(path)[0].body == "(1) first\n(2) second"

    def test_text_before_the_first_heading_is_ignored(self, tmp_path):
        path = build(
            tmp_path,
            [
                ("Title", "Version No. 098"),
                ("Normal", "Residential Tenancies Act 1997"),
                (SECTION, "\t31\tMaximum bond"),
                (BODY, "text"),
            ],
        )
        [section] = extract_sections(path)
        assert section.body == "text"


class TestTables:
    def test_flatten_joins_cells_with_pipes(self, tmp_path):
        document = docx.Document()
        _para(document, "\t31\tMaximum bond", SECTION)
        table = document.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Column A"
        table.cell(0, 1).text = "Column B"
        table.cell(1, 0).text = "1"
        table.cell(1, 1).text = "2"
        path = tmp_path / "t.docx"
        document.save(str(path))
        [section] = extract_sections(path)
        assert "Column A | Column B" in section.body
        assert "1 | 2" in section.body

    def test_flatten_table_skips_empty_cells(self):
        document = docx.Document()
        table = document.add_table(rows=1, cols=3)
        table.cell(0, 0).text = "a"
        table.cell(0, 2).text = "c"
        assert flatten_table(table) == "a | c"


class TestSectionRecord:
    def test_is_frozen(self):
        record = SectionRecord("31", "Maximum bond", "body")
        with pytest.raises(AttributeError):
            record.section_id = "32"  # type: ignore[misc]

    def test_text_sha_ignores_the_part_context(self):
        """`part` is context for excluding rooming-house Parts, not part of the text."""
        a = SectionRecord("31", "Maximum bond", "body", part="Part 2")
        b = SectionRecord("31", "Maximum bond", "body", part="Part 9")
        assert a.text_sha == b.text_sha

    def test_section_shas_maps_id_to_sha(self):
        records = [SectionRecord("31", "a", "x"), SectionRecord("44", "b", "y")]
        shas = section_shas(records)
        assert set(shas) == {"31", "44"}
        assert shas["31"] == records[0].text_sha
