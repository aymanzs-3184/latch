"""L3 fallback — PDF -> [SectionRecord] for versions published only as PDF (P9.1).

32 versions of the Act (v010, 1 July 1998 → v054, 1 August 2010) and every version of the 1998
Regulations exist only as PDF. Their text layer is good; what has to be reconstructed is the
structure the DOCX carries in its styles. The layout rules below were read off v010, v054 and
the 1998 Regulations on 2026-10-18 (see `docs/plans/phase-9-plan.md`):

| What | Where on the page (A4, points) | What we do |
|---|---|---|
| running header (title, Act number, Part, "s. 31") | 10 pt, top < 140 | dropped |
| page number, print codes | top > 715 | dropped |
| amendment side notes ("S. 31 amended by …") | 8 pt, x ≈ 85 or 463 | dropped (as `Side Note`) |
| "Authorised Version" watermark (1998-era files) | rotated letters, x ≈ 64 | dropped |
| table of provisions | 10 pt | dropped |
| section heading "31 What is the maximum bond?" | 12 pt, number at x < 182 | starts a section |
| heading continuation | x ≈ 184, right after a heading | joins the heading |
| body | 12 pt, x ≥ 186 | paragraphs, one per line |
| Part / Division / Subdivision headings | lines starting PART/Division/Subdivision | context |
| "SCHEDULES", "SCHEDULE 1", "ENDNOTES" | a line of its own | stop |

Paragraphs: inside a page a line pitch above `PARAGRAPH_GAP` starts a new paragraph (≈ 13.7 pt
within, ≈ 20 pt between). Across a page break there is no gap to read, so a line continues the
previous paragraph unless it starts with a label ("(1)", "(a)", "(iv)", "(4A)"), is a
"Penalty:" line, or the previous paragraph ended a sentence (". ; :").

The DOCX numbering label "Penalty:" is not in the DOCX text (`extract_sections` never sees it),
so it is dropped here too. Everything is then normalised exactly like the DOCX path.

The text still differs from the DOCX rendering of the same words in small ways (a stray space
before a full stop, a wrapped table); `bridge` (below) is what keeps those from opening
intervals.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from latch.legal.extract_sections import REPEALED_RE, SectionRecord, suffix_duplicates
from latch.legal.normalise import normalise
from latch.legal.versions import VersionMeta, sort_versions

log = logging.getLogger(__name__)

HEADING_MIN_SIZE: Final = 11.0  # body and headings are 12 pt; the table of provisions 10
MIN_BODY_SIZE: Final = 9.5  # notes inside a section are 10 pt; side notes 8
MIN_X: Final = 120.0  # left of this: side notes (x 85) and the watermark (x 64)
MAX_X: Final = 460.0  # right of this: right-hand side notes
MIN_TOP: Final = 140.0  # above this: running headers
MAX_TOP: Final = 715.0  # below this: page numbers and print codes
HEADING_MAX_X: Final = 182.0  # a section number starts left of this
CONTINUATION_MAX_X: Final = 188.0  # a wrapped heading line starts left of this
PARAGRAPH_GAP: Final = 16.5  # points between line tops that end a paragraph
LINE_TOLERANCE: Final = 3.0  # words whose tops differ by less share a line

HEADING_RE: Final = re.compile(r"^(\d+[A-Z]{0,4})\.?\s+(\S.*)$")
LABEL_RE: Final = re.compile(r"^\((?:\d+[A-Z]{0,2}|[a-z]{1,2}|[ivxlc]+|[A-Z]{1,2})\)(?:\s|$)")
PENALTY_RE: Final = re.compile(r"^Penalty:\s*")
# "Division 2—Bonds", "PART 2—RESIDENTIAL TENANCIES…": a number then a dash. Body text that
# merely wraps onto "Part 2 of the Water Industry Act" or "Division and—" has no such dash.
CONTEXT_RE: Final = re.compile(
    r"^(?:PART|Part|DIVISION|Division|SUBDIVISION|Subdivision)\s+\d+[A-Z]*\s*[\u2014\u2013-]"
)
STOP_RE: Final = re.compile(r"^(?:SCHEDULES?(?:\s+\d+[A-Z]?)?|ENDNOTES|NOTES)$")
SENTENCE_END: Final = (".", ";", ":")


@dataclass(frozen=True, slots=True)
class Line:
    """One printed line of body-sized text: its words joined, and where it starts."""

    text: str
    x0: float
    top: float
    page: int
    size: float = 12.0  # of the line's first word


def page_lines(words: Iterable[Mapping[str, object]], page: int) -> list[Line]:
    """Body-sized lines of one page, top to bottom (`words` as pdfplumber extracts them)."""
    kept = [
        w
        for w in words
        if float(str(w["size"])) >= MIN_BODY_SIZE
        and MIN_X <= float(str(w["x0"])) < MAX_X
        and MIN_TOP < float(str(w["top"])) < MAX_TOP
    ]
    kept.sort(key=lambda w: (float(str(w["top"])), float(str(w["x0"]))))
    rows: list[list[Mapping[str, object]]] = []
    for w in kept:
        if rows and abs(float(str(rows[-1][0]["top"])) - float(str(w["top"]))) < LINE_TOLERANCE:
            rows[-1].append(w)
        else:
            rows.append([w])
    lines = []
    for row in rows:
        row.sort(key=lambda w: float(str(w["x0"])))
        lines.append(
            Line(
                text=" ".join(str(w["text"]) for w in row),
                x0=float(str(row[0]["x0"])),
                top=float(str(row[0]["top"])),
                page=page,
                size=float(str(row[0]["size"])),
            )
        )
    return lines


def sections_from_lines(lines: Sequence[Line]) -> list[SectionRecord]:  # noqa: PLR0912, PLR0915
    # One pass over the lines; each branch is one layout rule from the table above, in order.
    """Assemble sections from body lines in reading order (see the module docstring)."""
    sections: list[SectionRecord] = []
    part = division = ""
    current: tuple[str, str] | None = None  # (section id, heading)
    current_context = ("", "")
    paragraphs: list[str] = []
    prev: Line | None = None
    in_heading = in_context = False
    started = False

    def close() -> None:
        nonlocal current
        if current is None:
            return
        body = normalise("\n".join(paragraphs))
        if not REPEALED_RE.match(body):
            sections.append(SectionRecord(current[0], current[1], body, *current_context))
        current = None

    for line in lines:
        text = line.text.strip()
        if not text:
            continue
        if started and STOP_RE.match(text):
            break
        is_heading_line = line.x0 < HEADING_MAX_X and line.size >= HEADING_MIN_SIZE
        heading = HEADING_RE.match(text) if is_heading_line else None
        if heading is not None:
            close()
            started, in_heading, in_context = True, True, False
            current = (heading.group(1), " ".join(heading.group(2).split()))
            current_context = (part, division)
            paragraphs = []
            prev = line
            continue
        if CONTEXT_RE.match(text) and line.size >= HEADING_MIN_SIZE:
            if text.upper().startswith("PART"):
                part, division = " ".join(text.split()), ""
            else:
                division = " ".join(text.split())
            in_heading, in_context = False, True
            prev = line
            continue
        if in_context and prev is not None and _wraps(line, prev):
            # "Division 2—Application of Act to tenancy agreements and rooming" / "houses"
            if division:
                division = f"{division} {text}"
            else:
                part = f"{part} {text}"
            prev = line
            continue
        in_context = False
        if current is None:
            prev = line
            continue
        if in_heading and prev is not None and line.x0 < CONTINUATION_MAX_X and _wraps(line, prev):
            current = (current[0], f"{current[1]} {text}")
            prev = line
            continue
        in_heading = False
        if _starts_paragraph(line, prev, paragraphs):
            paragraphs.append(PENALTY_RE.sub("", text))
        else:
            paragraphs[-1] = _join(paragraphs[-1], text)
        prev = line
    close()
    return sections


def _wraps(line: Line, prev: Line) -> bool:
    """`line` is the next printed line of the same block (same page, normal line pitch)."""
    return (
        line.page == prev.page
        and line.top - prev.top < PARAGRAPH_GAP
        and not LABEL_RE.match(line.text.strip())
    )


def _starts_paragraph(line: Line, prev: Line | None, paragraphs: Sequence[str]) -> bool:
    text = line.text.strip()
    if not paragraphs or prev is None:
        return True
    if LABEL_RE.match(text) or PENALTY_RE.match(text) or set(text) <= {"*", " "}:
        return True
    if line.page != prev.page:  # no gap to read across a page break
        return paragraphs[-1].rstrip().endswith(SENTENCE_END)
    return line.top - prev.top > PARAGRAPH_GAP


def _join(paragraph: str, text: str) -> str:
    """A wrapped line: a hyphen at the break stays and joins without a space."""
    if paragraph.endswith(("-", "\u2013", "\u2014")):
        return paragraph + text
    return f"{paragraph} {text}"


def extract_sections_pdf(pdf_path: Path) -> list[SectionRecord]:
    """Every section of one PDF-only version, in document order."""
    import pdfplumber  # noqa: PLC0415 - only the PDF-only versions need it

    lines: list[Line] = []
    with pdfplumber.open(str(pdf_path)) as pdf:
        for number, page in enumerate(pdf.pages):
            words = page.extract_words(extra_attrs=["size"])
            lines.extend(page_lines(words, number))
    sections = suffix_duplicates(pdf_path.name, sections_from_lines(lines))
    log.info("%s: %d sections from the PDF", pdf_path.name, len(sections))
    return sections


# ---- bridging --------------------------------------------------------------------------

_LOOSE_DROP: Final = re.compile(r"\s+|\||Penalty:")


def loose_key(record: SectionRecord) -> str:
    """The section's words with typesetting removed: same key = same law.

    Normalised (quotes, dashes, spaces unified), then every whitespace character, table bar
    and "Penalty:" label removed. Letters, digits and their order are untouched, so any
    amendment to the words changes the key.
    """
    return _LOOSE_DROP.sub("", normalise(record.heading) + normalise(record.body))


def bridge(
    older: Sequence[SectionRecord], newer: Sequence[SectionRecord]
) -> tuple[list[SectionRecord], int]:
    """`older` with every section whose loose key equals `newer`'s replaced by `newer`'s record.

    Returns (records, number bridged). Used from the newest version backwards, so a section
    that never changed carries one text — the DOCX rendering where there is one — through all
    its versions, and opens no interval at the PDF/DOCX boundary.
    """
    by_id = {r.section_id: r for r in newer}
    out: list[SectionRecord] = []
    bridged = 0
    for record in older:
        twin = by_id.get(record.section_id)
        if twin is not None and loose_key(twin) == loose_key(record):
            out.append(
                SectionRecord(
                    twin.section_id, twin.heading, twin.body, record.part, record.division
                )
            )
            bridged += 1
        else:
            out.append(record)
    return out, bridged


def records_for(
    versions: Sequence[VersionMeta], load: Callable[[VersionMeta], list[SectionRecord]]
) -> dict[tuple[str, str], list[SectionRecord]]:
    """{(act_id, version_label): records} for every version, PDF versions bridged.

    `load` parses one version (DOCX or PDF). Each instrument is walked from its newest
    version back; a PDF version is bridged against the version after it, already bridged.
    """
    out: dict[tuple[str, str], list[SectionRecord]] = {}
    ordered = sort_versions(versions)
    for act_id in sorted({v.act_id for v in ordered}):
        newer: list[SectionRecord] | None = None
        for version in reversed([v for v in ordered if v.act_id == act_id]):
            records = load(version)
            if version.filename.lower().endswith(".pdf") and newer is not None:
                records, bridged = bridge(records, newer)
                log.info(
                    "%s v%s: %d of %d sections unchanged from the next version",
                    act_id,
                    version.version_label,
                    bridged,
                    len(records),
                )
            out[(act_id, version.version_label)] = records
            newer = records
    return out


__all__ = [
    "Line",
    "bridge",
    "extract_sections_pdf",
    "loose_key",
    "page_lines",
    "records_for",
    "sections_from_lines",
]
