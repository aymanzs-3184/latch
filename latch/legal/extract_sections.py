"""L3 — DOCX -> [SectionRecord]. See docs/plans/legal.md "Section extraction".

Everything below was established by reading the real files (v055, v098, v114 of the Act and
v001 of the 2021 Regulations) on 2026-10-01, not guessed. The styles recorded in
`docs/DATA.md` are:

| Paragraph style | What it is | What we do |
|---|---|---|
| `Draft Heading 1` | a section heading, text `"\\t31\\tMaximum bond"` | starts a new section |
| `Draft Heading 2/3/4` | subsection `(1)`, paragraph `(a)`, subparagraph `(i)` | body |
| `Body Section (Sub)` | body text of a section with no subsection number | body |
| `Draft Penalty 2`, `Draft Definition 2` | penalties, definitions | body |
| `Stars` | `* * * * *`, the marker left where a provision was repealed | body (see below) |
| `Side Note` | "S. 31 amended by No. 45/2018 s. 23" — amendment history | **dropped** |
| `Shoulder Reference` | marginal reference | **dropped** |
| `toc 1/2/3` | the table of provisions at the front | **dropped** |
| `Heading - PART` | Part heading | context only, into `part` |
| `Heading - DIVISION` | Division **and** Subdivision headings | context only, into `division` |
| `Heading - ENDNOTES` | start of the amendment history | **stop** |

**Smart tags.** Word wraps some words in `w:smartTag` ("Victoria", "Sale", "Caravan Parks",
place names in the Interpretation of Legislation Act). python-docx's `Paragraph.text` reads
only the paragraph's direct runs and hyperlinks, so those words vanished ("in right of , but").
`paragraph_text` also descends into smart tags, custom XML, simple fields, insertions and
content controls (P9, 2026-10-18; `PARSER_VERSION` 2).

**Duplicate numbers.** A version can really number two sections the same way: the
Interpretation of Legislation Act has two s 38I (No. 30/2013 and No. 36/2013). The first in
document order keeps the id and each later one is stored as `38I-2`, `38I-3`, … (P9.2).

Two boundaries matter, and missing either corrupts the corpus:

- **Endnotes.** The amendment history at the back changes whenever *any* amendment lands,
  so including it would make every section look modified at every version.
- **Schedules.** Schedule clauses are also `Draft Heading 1` and are numbered from 1, so
  Schedule 1 clause 1 would collide with section 1. In v098 that is 17 colliding ids
  across 980 headings. Parsing stops at the "Schedules" heading.

`Side Note` paragraphs are dropped for the same reason as the endnotes: they carry the
amendment history inline, so a section's text would change whenever a *neighbouring*
provision was amended, producing intervals that represent nothing.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import docx
from docx.document import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

from latch.legal.normalise import normalise, text_sha

log = logging.getLogger(__name__)

# Bump when this parser or `normalise` changes what it produces; rulegen's section cache and
# the offline snapshot key on it. 2 = smart-tag text kept, duplicate ids suffixed (P9).
PARSER_VERSION: Final = "2"

SECTION_HEADING_STYLE: Final = "Draft Heading 1"

# Styles whose text is never part of a section's operative text.
DROP_STYLES: Final[frozenset[str]] = frozenset(
    {"Side Note", "Shoulder Reference", "Draft Side Note"}
)
# Part headings: "Part 3—Rooming houses—Residency rights and duties". `rulegen` excludes
# whole Parts (rooming houses, caravan parks, site agreements, SDA) when it looks for the
# provisions behind a rule, so the Part is tracked separately from the Division.
PART_STYLES: Final[frozenset[str]] = frozenset({"Heading - PART"})
# Division and Subdivision headings. The Act gives both the one style, so `division` holds
# whichever came last — breadcrumb context, not a key.
DIVISION_STYLES: Final[frozenset[str]] = frozenset(
    {"Heading - DIVISION", "Normal Division", "Heading - SUBDIVISION"}
)
# Part/Division headings: tracked for context, never part of a section body.
CONTEXT_STYLES: Final[frozenset[str]] = PART_STYLES | DIVISION_STYLES
# Everything past one of these is amendment history or schedules, not the Act.
STOP_STYLES: Final[frozenset[str]] = frozenset(
    {
        "Heading - ENDNOTES",
        # The 2011-era files mark the schedules with their own styles rather than a
        # "Heading - PART" divider (v055 uses "Heading - SCHEDULE" + "Schedule No.").
        "Heading - SCHEDULE",
        "Schedule No.",
        "Amnd Schedule No.",
    }
)
# The first word of a heading that ends the Act's operative text. The Act has a bare
# "Schedules" divider; the Regulations jump straight to "Schedule 1-Forms", so the
# test is on the first word, not the whole heading.
STOP_FIRST_WORDS: Final[frozenset[str]] = frozenset(
    {"schedule", "schedules", "endnote", "endnotes"}
)

# "\t31\tMaximum bond", and the style-less fallback "31  Maximum bond".
HEADING_RE: Final = re.compile(r"^\s*(\d+[A-Z]{0,4})[\t ]{1,3}(\S.*)$")
# A repealed provision leaves only a row of stars behind.
STARS_RE: Final = re.compile(r"^[\s*]*$")
REPEALED_RE: Final = re.compile(r"^\s*(repealed|\*[\s*]*)\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class SectionRecord:
    """One section of one version of one instrument."""

    section_id: str  # "31", "44A", "91ZZA" — no "s" prefix, no subsection
    heading: str
    body: str  # subsections kept, one per line, "(1) …"
    part: str = ""  # the enclosing Part; context, not stored. Excludes rooming-house Parts
    division: str = ""  # the enclosing Division or Subdivision; context, not stored

    @property
    def text_sha(self) -> str:
        """sha256 of the normalised heading + body."""
        return text_sha(self.heading, self.body)


@dataclass
class _Open:
    """A section being accumulated."""

    section_id: str
    heading: str
    part: str
    division: str
    lines: list[str] = field(default_factory=list)


def iter_block_items(document: Document) -> Iterator[Paragraph | Table]:
    """Paragraphs and tables in document order.

    `document.paragraphs` silently omits tables, and the Act puts real operative content in
    them (64 tables in v098), so the body's XML children are walked directly.
    """
    body = document.element.body
    for child in body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            yield Paragraph(child, document)
        elif tag == "tbl":
            yield Table(child, document)


# Elements whose runs are part of the paragraph's visible text; python-docx's
# `Paragraph.text` only reads direct `w:r` / `w:hyperlink` children.
_TEXT_CONTAINERS: Final[frozenset[str]] = frozenset(
    {"hyperlink", "smartTag", "customXml", "fldSimple", "ins", "sdt", "sdtContent"}
)


def paragraph_text(paragraph: Paragraph) -> str:
    """The visible text of a paragraph, including runs inside smart tags and fields.

    Deleted revisions (`w:del`), field codes (`w:instrText`) and text boxes are not visible
    paragraph text and are skipped, as python-docx skips them.
    """
    out: list[str] = []

    def walk(element: object) -> None:
        for child in element.iterchildren():  # type: ignore[attr-defined]  # lxml element
            tag = str(child.tag).rsplit("}", 1)[-1]
            if tag == "r":
                out.append(child.text)  # CT_R.text: w:t, w:tab, w:br, w:noBreakHyphen, ...
            elif tag in _TEXT_CONTAINERS:
                walk(child)

    walk(paragraph._p)
    return "".join(out)


def flatten_table(table: Table) -> str:
    """A table as one line per row, cells joined with ' | ' (docs/plans/legal.md §5)."""
    rows = []
    for row in table.rows:
        cells = [
            " ".join(" ".join(paragraph_text(p) for p in cell.paragraphs).split())
            for cell in row.cells
        ]
        line = " | ".join(c for c in cells if c)
        if line:
            rows.append(line)
    return "\n".join(rows)


def _heading_parts(text: str) -> tuple[str, str] | None:
    """('31', 'Maximum bond') from a heading paragraph, or None if it isn't one."""
    match = HEADING_RE.match(text.replace(chr(0x00A0), " "))
    if match is None:
        return None
    return match.group(1), " ".join(match.group(2).split())


def _context(style: str, text: str, part: str, division: str) -> tuple[str, str]:
    """Track the enclosing Part and Division.

    A new Part resets the Division: the first sections of Part 3 are not still in the
    last Division of Part 2, and `rulegen` excludes whole Parts, so a stale Division
    would mislabel them.
    """
    heading = " ".join(text.split())
    if style in PART_STYLES:
        return (heading or part), ""
    return part, (heading or division)


def _is_stop(text: str, style: str) -> bool:
    """True at the Endnotes or Schedules heading - everything after is not the Act."""
    if style in STOP_STYLES:
        return True
    if style not in CONTEXT_STYLES:
        return False
    first_word = " ".join(text.split()).lower().split(" ")[0].strip(".:")
    # "Schedule 1-Forms" has no space before the dash, so split on it too.
    first_word = re.split("[-" + chr(0x2013) + chr(0x2014) + "]", first_word)[0]
    return first_word in STOP_FIRST_WORDS


def _is_ignorable(style: str) -> bool:
    """Styles whose text is never part of a section: the front table of provisions, and
    the amendment-history annotations (see the module docstring for why)."""
    return style.startswith("toc") or style in DROP_STYLES


def extract_sections(docx_path: Path) -> list[SectionRecord]:
    """Every section of one instrument version, in document order.

    Sections whose body is only "Repealed" or a row of stars are treated as **absent** and
    are not returned, so `diff.py` closes their interval at that version — which is what a
    repeal means.
    """
    document = docx.Document(str(docx_path))
    sections: list[SectionRecord] = []
    current: _Open | None = None
    part = ""
    division = ""
    started = False  # True once the table of provisions is behind us

    def close() -> None:
        nonlocal current
        if current is None:
            return
        body = normalise("\n".join(current.lines))
        if not REPEALED_RE.match(body):
            sections.append(
                SectionRecord(
                    current.section_id, current.heading, body, current.part, current.division
                )
            )
        current = None

    for block in iter_block_items(document):
        if isinstance(block, Table):
            if current is not None:
                current.lines.append(flatten_table(block))
            continue

        style = block.style.name if block.style is not None else ""
        text = paragraph_text(block)

        if _is_stop(text, style):
            break
        if _is_ignorable(style):  # table of provisions, amendment history
            continue
        if style in CONTEXT_STYLES:
            part, division = _context(style, text, part, division)
            started = True
            continue
        if style == SECTION_HEADING_STYLE:
            parsed = _heading_parts(text)
            if parsed is None:
                if text.strip():
                    log.debug("unparsable section heading: %r", text[:60])
                continue
            close()
            started = True
            current = _Open(parsed[0], parsed[1], part, division)
            continue
        if current is not None and text.strip() and not STARS_RE.match(text):
            current.lines.append(" ".join(text.split()))
        elif current is not None and STARS_RE.match(text) and text.strip():
            current.lines.append("*****")
        elif not started:
            continue

    close()
    return suffix_duplicates(docx_path.name, sections)


def suffix_duplicates(source: str, sections: list[SectionRecord]) -> list[SectionRecord]:
    """Later sections that repeat an id become `<id>-2`, `<id>-3`, … (P9.2).

    Real law can do this (IOLA s 38I, twice). It can also mean a boundary (Schedules,
    endnotes) was missed, so every suffixed id is logged.
    """
    seen: dict[str, int] = {}
    out: list[SectionRecord] = []
    renamed: list[str] = []
    for record in sections:
        n = seen.get(record.section_id, 0) + 1
        seen[record.section_id] = n
        if n == 1:
            out.append(record)
            continue
        new_id = f"{record.section_id}-{n}"
        renamed.append(new_id)
        out.append(SectionRecord(new_id, record.heading, record.body, record.part, record.division))
    if renamed:
        log.warning("%s: duplicate section numbers stored as %s", source, ", ".join(renamed[:5]))
    return out


def section_shas(sections: list[SectionRecord]) -> dict[str, str]:
    """{section_id: text_sha} for one version — the input `diff.build_intervals` wants."""
    return {record.section_id: record.text_sha for record in sections}


__all__ = [
    "CONTEXT_STYLES",
    "DIVISION_STYLES",
    "DROP_STYLES",
    "PARSER_VERSION",
    "PART_STYLES",
    "SECTION_HEADING_STYLE",
    "SectionRecord",
    "extract_sections",
    "flatten_table",
    "iter_block_items",
    "paragraph_text",
    "section_shas",
    "suffix_duplicates",
]
