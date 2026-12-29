"""Form 1-aware clause segmentation. Pure: redacted PageText in, Clauses out.

How a lease is cut up (docs/plans/extraction.md, "Segmenter"):

1. Pages become one stream of lines. Each line keeps its page number, its word boxes and
   the layout hints text_layer found (bold font, source paragraph).
2. Page furniture is dropped: a header/footer on >= 60% of pages, page numbers, and
   signature lines ("Renter signature: ______", "/s/ [PERSON_1]").
3. The lease is a Form 1 when most of its first numbered headings read like Form 1 items
   ("1. Rental provider details", "5. Rent"). Each item then starts a `standard` clause.
   A number only counts if it is the next one in sequence, so a wrapped line starting
   "3 months" is not mistaken for item 3. Text before item 1 (the form title, the Act
   reference) is not a clause. In any other lease a numbered list is a list of terms.
4. An "Additional terms" heading starts the `additional_terms` section. Text after the
   heading on the same line ("Additional Terms: The renter must ...") is its first term.
5. Loose text (additional terms, or all of a lease that isn't a Form 1, `unknown`) is cut
   into clauses at, strongest signal first:
   - a numbered or bulleted line ("1.", "8.1", "A1.", "(b)", "-"), which runs to the next;
   - a bold heading, when the section has some; the heading keeps the paragraph under it;
   - a new paragraph: the source paragraph changes (a tagged PDF, e.g. a converted .docx),
     or, without that, a clear vertical gap or a "Label: value" line.
   A short "Signed by each party:" line ends the terms; the signature block is dropped.
6. Short pieces are merged: a heading-like line ("SC1 Security arrangements") into the
   clause after it, anything else under 20 chars into the clause before it.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Literal

from latch.contracts import BBox, Clause, ClauseId, DocumentRef, PageText, Word

Section = Literal["standard", "additional_terms", "unknown"]

# "1. Rental provider", "7) Urgent repairs", "Item 12 Bond"
_ITEM = re.compile(r"^\s*(?:Item\s+)?(\d{1,2})[.)]?\s+(\S.*)$", re.IGNORECASE)
# How Form 1 item headings start, in every era ("Rental provider details", "Landlord")
_FORM1_HEAD = re.compile(
    r"^(?:date|rental\s+provider|landlord|renter|tenant|premises|address|length|fixed|"
    r"periodic|rent\b|bond|urgent|repairs|notices?|service|agent|owners|standard\s+terms|"
    r"additional\s+terms|signatures?|condition|utilit|keys?)",
    re.IGNORECASE,
)
# "Additional terms", "Additional terms (optional)", "15. Additional terms: The renter ..."
_AT_HEADING = re.compile(
    r"^\s*(?:(?:Item\s+)?\d{1,2}[.)]?\s+)?additional\s+terms\b(.*)$", re.IGNORECASE
)
# What may sit between the heading and a term on the same line: ":", "(optional)", " - "
_AT_HEADING_TAIL = re.compile(r"^[\s:.\-\u2013]*(?:\([^)]*\)[\s:.\-\u2013]*)?")
# A list item in loose text: "A1.", "1.", "8.1", "8.1.", "(a)", "b)", or a "-", "*",
# bullet or en dash. "8.1" needs no closing dot; a bare "3" does (it may be "3 months").
_LIST_ITEM = re.compile(
    r"^\s*(?:\(?(?:[A-Z]{0,2}\d{1,2}(?:\.\d{1,2})*|[a-z])[.)]"
    r"|[A-Z]{0,2}\d{1,2}(?:\.\d{1,2})+"
    r"|[-*\u2022\u2013])\s+(\S.*)$"
)
# "Rent: $600 per week", "Bond - $2,400" (en dash): a particulars line, one clause each
_LABEL = re.compile(
    r"^\s*[A-Z][\w'\u2019()/&-]*(?:\s+[\w'\u2019()/&-]+){0,4}\s*(?::|\s\u2013)\s*\S"
)
# "Terms:", "Special conditions:": a heading for what follows
_LABEL_ONLY = re.compile(r"^\s*[A-Z][^:]{0,40}:\s*$")
# "SC2 Funds before key collection", "C3 Security record", "4.2 Pets"
_CLAUSE_CODE = re.compile(r"^\s*[A-Z]{0,3}\d{1,2}(?:\.\d{1,2})*\b")

_PAGE_NUMBER = re.compile(r"^\s*page\s+\d+(\s+of\s+\d+)?\s*$", re.IGNORECASE)
# "Renter 1: /s/ [PERSON_1]", "Tenant Signature: ________ Date: ________"
_SIGNATURE = re.compile(r"/s/|(?=.*_{3,})(?=.*\b(?:sign\w*|date|witness|name)\b)", re.IGNORECASE)
# "Signed by each party:", "Signatures", "Executed as an agreement"
_SIGN_OFF = re.compile(r"^\s*(?:signed|signatures?|executed)\b[^.]{0,60}$", re.IGNORECASE)
# A redaction placeholder is never bold; it mustn't stop a bold heading from counting.
_PLACEHOLDER = re.compile(r"^\W*\[[A-Z]+_\d+\]\W*$")

FURNITURE_SHARE = 0.6  # a line on at least this share of pages is a header/footer
MIN_FURNITURE_PAGES = 2  # one page has no headers to repeat
MIN_FRAGMENT_CHARS = 20  # shorter loose pieces join the clause before them
PARAGRAPH_GAP = 1.8  # a gap this many times the tightest line gap starts a paragraph
FORM1_ITEMS_CHECKED = 5  # how many leading item headings decide "is this a Form 1"
MAX_HEADING_WORDS = 8
MAX_SIGN_OFF_WORDS = 8


@dataclass(frozen=True)
class _Line:
    page: int
    text: str
    words: tuple[Word, ...]  # empty when the text and word list don't line up

    @property
    def top(self) -> float | None:
        return min(w.y0 for w in self.words) if self.words else None

    @property
    def bottom(self) -> float | None:
        return max(w.y1 for w in self.words) if self.words else None

    @property
    def bold(self) -> bool:
        """Every (non-placeholder) word is bold."""
        words = [w for w in self.words if not _PLACEHOLDER.match(w.text)]
        return bool(words) and all(w.bold for w in words)

    @property
    def first_paragraph(self) -> int | None:
        """The source paragraph the line starts in (first word that knows it)."""
        return next((w.paragraph for w in self.words if w.paragraph is not None), None)

    @property
    def last_paragraph(self) -> int | None:
        """The source paragraph the line ends in. Differs from the first in a table row:
        "Term | 6-month fixed term ..." holds the label cell and the value cell."""
        return next((w.paragraph for w in reversed(self.words) if w.paragraph is not None), None)


@dataclass
class _Block:
    """A clause being built: its lines and the text with any numbering stripped."""

    section: Section
    item_ref: str | None
    lines: list[_Line] = field(default_factory=list)
    parts: list[str] = field(default_factory=list)

    def add(self, line: _Line, text: str | None = None) -> None:
        self.lines.append(line)
        self.parts.append(line.text if text is None else text)

    @property
    def text(self) -> str:
        return " ".join(" ".join(self.parts).split())


class FormSegmenter:
    """Implements Segmenter."""

    def segment(self, doc: DocumentRef, pages: Sequence[PageText]) -> list[Clause]:
        lines = _drop_furniture(_lines(pages), len(pages))
        return _clauses(doc, _merge_fragments(_blocks(lines)))


# --- lines ----------------------------------------------------------------------------


def _lines(pages: Sequence[PageText]) -> list[_Line]:
    """Split each page's text on newlines and give every line its own words.

    text_layer joins words with " " inside a line and "\\n" between lines, in the same
    order as `words`, so each line takes the next len(line.split()) words. If that ever
    stops matching, the line keeps its text but loses its boxes (bbox becomes None).
    """
    out: list[_Line] = []
    for page in sorted(pages, key=lambda p: p.page):
        i = 0
        for text in page.text.split("\n"):
            n = len(text.split())
            words = page.words[i : i + n]
            i += n
            aligned = " ".join(w.text for w in words) == " ".join(text.split())
            out.append(_Line(page.page, text, tuple(words) if aligned else ()))
    return out


def _drop_furniture(lines: list[_Line], n_pages: int) -> list[_Line]:
    """Drop blank lines, page numbers ("Page 2 of 6", even on a one-page photo), signature
    lines, and lines repeated on most pages."""
    lines = [
        ln
        for ln in lines
        if ln.text.strip() and not _PAGE_NUMBER.match(ln.text) and not _SIGNATURE.search(ln.text)
    ]
    if n_pages < MIN_FURNITURE_PAGES:
        return lines

    def key(ln: _Line) -> str:
        return re.sub(r"\d+", "#", " ".join(ln.text.lower().split()))

    pages_with: dict[str, set[int]] = {}
    for ln in lines:
        pages_with.setdefault(key(ln), set()).add(ln.page)
    cutoff = max(MIN_FURNITURE_PAGES, FURNITURE_SHARE * n_pages)
    return [ln for ln in lines if len(pages_with[key(ln)]) < cutoff]


# --- grouping lines into clauses ------------------------------------------------------


def _is_form1(lines: list[_Line]) -> bool:
    """True when the first few in-sequence numbered headings before the additional terms
    mostly look like Form 1 items (at least half, and at least two of them). A lease with
    "Terms: 1. The tenant must ..." is not a Form 1, nor is one whose only numbered list
    sits under "Additional terms"."""
    heads: list[str] = []
    for line in lines:
        item = _ITEM.match(line.text)
        if item and int(item.group(1)) == len(heads) + 1:
            heads.append(item.group(2))
        if _AT_HEADING.match(line.text) or len(heads) == FORM1_ITEMS_CHECKED:
            break  # a Form 1's items come before its additional terms
    hits = sum(1 for h in heads if _FORM1_HEAD.match(h))
    return bool(heads) and 2 * hits >= len(heads) and hits >= min(2, len(heads))


def _blocks(lines: list[_Line]) -> list[_Block]:
    """Form 1 items, the additional-terms section, and loose text, in reading order."""
    form1 = _is_form1(lines)
    blocks: list[_Block] = []
    current: _Block | None = None  # the Form 1 item being filled
    last_item = 0
    in_at = False
    loose: list[_Line] = []  # text outside any Form 1 item, cut up by _split

    def flush() -> None:
        # In a Form 1, loose text outside additional terms is the preamble: not a clause
        if loose and (in_at or not form1):
            blocks.extend(_split(loose, "additional_terms" if in_at else "unknown"))
        loose.clear()

    for line in lines:
        heading = _AT_HEADING.match(line.text)
        if heading:
            n = _ITEM.match(line.text)
            if form1 and n and int(n.group(1)) == last_item + 1:
                last_item += 1
            flush()
            current, in_at = None, True
            first_term = _after_heading(line, heading.group(1))
            if first_term is not None:
                loose.append(first_term)
            continue

        item = _ITEM.match(line.text) if form1 else None
        is_next_item = item is not None and int(item.group(1)) == last_item + 1
        # Inside additional terms, "1." is a term, unless the form's items have started
        # and this is the next one (the section has ended).
        if item and is_next_item and not (in_at and last_item == 0):
            flush()
            last_item += 1
            current = _Block("standard", str(last_item))
            current.add(line, item.group(2))
            blocks.append(current)
            in_at = False
            continue

        if current is not None and not in_at:
            current.add(line)
        else:
            loose.append(line)

    flush()
    return blocks


def _after_heading(line: _Line, tail: str) -> _Line | None:
    """The term written on the heading's own line, as a line of its own (or None)."""
    text = _AT_HEADING_TAIL.sub("", tail, count=1).strip()
    if not text:
        return None
    n = len(text.split())
    words = line.words[-n:] if line.words else ()
    aligned = " ".join(w.text for w in words) == " ".join(text.split())
    return _Line(line.page, text, words if aligned else ())


def _split(lines: list[_Line], section: Section) -> list[_Block]:
    """Cut loose text into clauses. See the module docstring, step 5."""
    lines = _before_sign_off(lines)
    headings = any(ln.bold for ln in lines) and not all(ln.bold for ln in lines)
    usual_gap = _usual_gap(lines)

    blocks: list[_Block] = []
    numbered = False  # the current clause began at a list number
    prev: _Line | None = None
    for line in lines:
        item = _LIST_ITEM.match(line.text)
        if item:
            blocks.append(_Block(section, None))
            blocks[-1].add(line, item.group(1))
            numbered = True
        elif prev is None or _starts_clause(prev, line, numbered, headings, usual_gap):
            blocks.append(_Block(section, None))
            blocks[-1].add(line)
            numbered = False
        else:
            blocks[-1].add(line)
        prev = line
    return blocks


def _starts_clause(
    prev: _Line, line: _Line, numbered: bool, headings: bool, usual_gap: float | None
) -> bool:
    """Does `line` (not a list item) start a new clause after `prev`?"""
    if headings and line.bold and not prev.bold:
        return True  # a heading starts a clause ...
    if headings and prev.bold:
        # ... and takes the paragraph under it, unless that is a particulars line: a title
        # above "Premises: ..." isn't its heading
        return _LABEL.match(line.text) is not None
    if numbered:
        return False  # a numbered term runs until the next number
    # The source document's own paragraphs: a new one starts where the previous line's
    # last paragraph doesn't carry on (a wrapped table cell carries on, the next row doesn't)
    if line.first_paragraph is not None and prev.last_paragraph is not None:
        return line.first_paragraph != prev.last_paragraph
    return (
        _is_gap(prev, line, usual_gap)
        or _LABEL.match(line.text) is not None
        or _LABEL_ONLY.match(line.text) is not None
    )


def _before_sign_off(lines: list[_Line]) -> list[_Line]:
    """Lines up to a short "Signed by each party:" line; what follows is signatures."""
    for i, line in enumerate(lines):
        if _SIGN_OFF.match(line.text) and len(line.text.split()) <= MAX_SIGN_OFF_WORDS:
            return lines[:i]
    return lines


def _usual_gap(lines: list[_Line]) -> float | None:
    """Normal line spacing = the tightest gap between lines on the same page. A median
    would be thrown off when half the gaps are paragraph breaks (short paragraphs)."""
    gaps = [
        b_top - a_bottom
        for a, b in pairwise(lines)
        if a.page == b.page
        and (a_bottom := a.bottom) is not None
        and (b_top := b.top) is not None
        and b_top > a_bottom
    ]
    return min(gaps) if gaps else None


def _is_gap(prev: _Line, line: _Line, usual_gap: float | None) -> bool:
    """A clear vertical gap between two lines on the same page."""
    if usual_gap is None or prev.page != line.page:
        return False
    bottom, top = prev.bottom, line.top
    if bottom is None or top is None:
        return False
    return top - bottom > PARAGRAPH_GAP * usual_gap


def _merge_fragments(blocks: list[_Block]) -> list[_Block]:
    """Join short loose pieces to a neighbour in the same section: a heading-like line to
    the clause after it, a stray "No pets." line to the clause before it. A heading isn't
    put in front of a "Label: value" line: a title above the particulars isn't theirs."""
    out: list[_Block] = []
    heading: _Block | None = None  # waiting to be put in front of the next clause
    for b in blocks:
        if heading is not None:
            if b.section == heading.section and not _LABEL.match(b.text):
                b.lines[:0] = heading.lines
                b.parts[:0] = heading.parts
            else:
                out.append(heading)
            heading = None

        prev = out[-1] if out else None
        if b.section != "standard" and _looks_like_heading(b):
            heading = b
        elif (
            prev is not None
            and b.section != "standard"
            and b.section == prev.section
            and len(b.text) < MIN_FRAGMENT_CHARS
            and not _LABEL.match(b.text)  # "Bond: $2,400" is a clause of its own
            and not _own_paragraph(prev, b)  # nor is a row the source keeps separate
        ):
            prev.lines.extend(b.lines)
            prev.parts.extend(b.parts)
        else:
            out.append(b)

    if heading is not None:  # nothing after it to join
        out.append(heading)
    return out


def _own_paragraph(prev: _Block, b: _Block) -> bool:
    """The source document (a tagged PDF) says `b` starts a paragraph of its own."""
    first, last = b.lines[0].first_paragraph, prev.lines[-1].last_paragraph
    return first is not None and last is not None and first != last


def _looks_like_heading(b: _Block) -> bool:
    """One short line with no closing punctuation that is bold, starts with a clause code,
    or is in Title Case. A "Label: value" line is a clause, not a heading."""
    if len(b.lines) != 1 or not b.text:
        return False
    words = b.text.split()
    if len(words) > MAX_HEADING_WORDS or b.text[-1] in ".;,!?" or _LABEL.match(b.text):
        return False
    long_words = [w for w in words if len(w) > 3]  # noqa: PLR2004 — skips "of", "the", "and"
    title_case = bool(long_words) and all(w[0].isupper() for w in long_words)
    return b.lines[0].bold or _CLAUSE_CODE.match(b.text) is not None or title_case


# --- output ---------------------------------------------------------------------------


def _clauses(doc: DocumentRef, blocks: list[_Block]) -> list[Clause]:
    out: list[Clause] = []
    n_additional = 0
    for b in blocks:
        if not b.text:
            continue
        item_ref = b.item_ref
        if b.section == "additional_terms":
            n_additional += 1
            item_ref = f"additional-{n_additional}"
        ordinal = len(out)
        out.append(
            Clause(
                clause_id=ClauseId(f"c{ordinal:04d}"),
                document_id=doc.document_id,
                ordinal=ordinal,
                text=b.text,
                page=b.lines[0].page,
                bbox=_bbox(b.lines),
                item_ref=item_ref,
                section=b.section,
            )
        )
    return out


def _bbox(lines: list[_Line]) -> BBox | None:
    """Union of the word boxes on the clause's first page."""
    page = lines[0].page
    words = [w for ln in lines if ln.page == page for w in ln.words]
    if not words:
        return None
    return BBox(
        page=page,
        x0=min(w.x0 for w in words),
        y0=min(w.y0 for w in words),
        x1=max(w.x1 for w in words),
        y1=max(w.y1 for w in words),
    )
