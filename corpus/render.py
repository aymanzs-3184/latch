"""Lay a case out as a lease and write the clean tier: a text-layer PDF.

The plan's full route (docxtpl -> LibreOffice -> pdftoppm, plus scan/photo tiers) needs the
prescribed-form templates and a pinned toolchain (Dockerfile.corpus). Until that exists this
module renders the **clean tier** directly: a small, dependency-free PDF in Courier.

Courier is monospaced (every glyph is 0.6 em wide), so each word's box is exact, which gives
`pages.json` (the text layer privacy's recall test reads) and the ground-truth
`field_boxes` without any PDF parsing. The wording is our own summary of the Form 1
structure (2021) and the pre-2021 tenancy agreement, not a copy of either form.
"""

from __future__ import annotations

import random
import textwrap
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Final

from corpus.inject import Parties
from corpus.sample import CaseSpec
from corpus.schema import ManifestClause
from latch.contracts import BBox, Era, FieldName, PageText, Word
from latch.legal.eras import term

# Page geometry, in PDF points (A4).
PAGE_W: Final = 595.0
PAGE_H: Final = 842.0
MARGIN_X: Final = 56.0
MARGIN_TOP: Final = 64.0
FONT_PT: Final = 9.5
CHAR_W: Final = FONT_PT * 0.6  # Courier advance width
ASCENT: Final = FONT_PT * 0.8
DESCENT: Final = FONT_PT * 0.2
LINE_PT: Final = 14.0
LINES_PER_PAGE: Final = 50
WRAP: Final = 84  # characters per line

PERIOD_WORDS: Final = {
    "week": "per week",
    "fortnight": "per fortnight",
    "calendar_month": "per calendar month",
}


@dataclass
class Layout:
    """Printed lines, plus where each truth value sits: field -> (line index, start, end)."""

    lines: list[str] = field(default_factory=list)
    spans: dict[FieldName, tuple[int, int, int]] = field(default_factory=dict)

    def add(self, text: str, marks: dict[FieldName, str] | None = None) -> None:
        """Add one line (wrapped if long); `marks` names the field values printed in it."""
        if marks:
            # Lines that carry a field value are kept short, so they never wrap.
            if len(text) > WRAP:
                raise ValueError(f"a field line is too long to keep on one line: {text!r}")
            for name, printed in marks.items():
                start = text.index(printed)
                self.spans[name] = (len(self.lines), start, start + len(printed))
            self.lines.append(text)
            return
        self.lines.extend(textwrap.wrap(text, WRAP) or [""])


# ---- printing values --------------------------------------------------------------------


def print_money(amount: Decimal) -> str:
    """$2,686.67"""
    return f"${amount:,.2f}"


def print_date(d: date, style: str) -> str:
    """'29 March 2021' or '29/03/2021'."""
    if style == "long":
        return f"{d.day} {d.strftime('%B %Y')}"
    return d.strftime("%d/%m/%Y")


# ---- the lease --------------------------------------------------------------------------


def _add_parties(out: Layout, parties: Parties, provider: str, renter: str) -> None:
    """Sections 1-2: the rental provider (and agent) and the renters, with contact details."""
    out.add(f"1. {provider.capitalize()} details")
    out.add(f"   Name: {parties.provider.name}")
    out.add(f"   Phone: {parties.provider.phone}   Email: {parties.provider.email}")
    if parties.agent and parties.agency:
        out.add(f"   Managing agent: {parties.agent.name}, {parties.agency}")
        out.add(f"   Agent phone: {parties.agent.phone}   Email: {parties.agent.email}")
    out.add(f"2. {renter.capitalize()} details")
    for person in parties.renters:
        out.add(f"   Name: {person.name}")
        out.add(f"   Phone: {person.phone}   Email: {person.email}")
    if parties.dob:
        out.add(f"   Date of birth: {parties.dob}")
    if parties.passport:
        out.add(f"   Passport number: {parties.passport}")
    out.add("")


def _add_lease_terms(out: Layout, spec: CaseSpec, premises: str, d: Callable[[date], str]) -> None:
    """Sections 3-6: premises, dates, rent and bond. Every truth value is marked."""
    out.add("3. Premises")
    out.add(f"   Address: {premises}")
    out.add("4. Length of the agreement")
    start = d(spec.start_date)
    if spec.end_date is None:
        out.add(f"   Periodic agreement starting on: {start}", {FieldName.START_DATE: start})
    else:
        end = d(spec.end_date)
        out.add(f"   Start date: {start}", {FieldName.START_DATE: start})
        out.add(f"   End date: {end}", {FieldName.END_DATE: end})
    out.add("5. Rent")
    money = print_money(spec.rent_amount)
    period = PERIOD_WORDS[spec.rent_period]
    out.add(
        f"   Rent amount: {money} {period}",
        {FieldName.RENT_AMOUNT: money, FieldName.RENT_PERIOD: period},
    )
    out.add("   Rent is payable in advance by bank transfer.")
    out.add("6. Bond")
    bond = print_money(spec.bond_amount)
    out.add(f"   Bond amount: {bond}", {FieldName.BOND_AMOUNT: bond})
    out.add("   The bond will be lodged with the Residential Tenancies Bond Authority.")
    out.add("")


def layout_lease(
    spec: CaseSpec, parties: Parties, clauses: list[ManifestClause], rng: random.Random
) -> Layout:
    """The lease as printed lines, era-appropriate wording."""
    style = rng.choice(("long", "numeric"))
    renter = term("renter", spec.era)
    provider = term("rental_provider", spec.era)
    out = Layout()

    def d(x: date) -> str:
        return print_date(x, style)

    # Heading and date of agreement.
    if spec.era is Era.PRE_2021:
        out.add("RESIDENTIAL TENANCY AGREEMENT")
        out.add("Made under the Residential Tenancies Act 1997 (Vic)")
    else:
        out.add("RESIDENTIAL RENTAL AGREEMENT (FIXED TERM OR PERIODIC)")
        out.add("Made under section 26 of the Residential Tenancies Act 1997 (Vic)")
    out.add("Synthetic test document - not a real agreement.")
    out.add("")
    agreed = d(spec.agreement_date)
    out.add(f"Date this agreement is made: {agreed}", {FieldName.AGREEMENT_DATE: agreed})
    out.add("")

    _add_parties(out, parties, provider, renter)

    _add_lease_terms(out, spec, parties.premises, d)

    # Standard terms (short) and the additional terms.
    out.add("7. Standard terms")
    out.add(
        f"   The {renter} and the {provider} agree to the standard terms set out in the "
        "regulations, which form part of this agreement."
    )
    out.add("8. Additional terms")
    for clause in clauses:
        out.add(f"   8.{clause.ordinal + 1} {clause.text}")
    out.add("")
    out.add("Signed by each party:")
    out.add(f"   {provider.capitalize()}: {parties.provider.name}")
    for person in parties.renters:
        out.add(f"   {renter.capitalize()}: {person.name}")
    return out


# ---- text layer and boxes ---------------------------------------------------------------


def _position(line_index: int) -> tuple[int, float]:
    """(page number, baseline y from the top) of a line."""
    page = line_index // LINES_PER_PAGE + 1
    row = line_index % LINES_PER_PAGE
    return page, MARGIN_TOP + row * LINE_PT


def _box(line_index: int, start: int, end: int) -> BBox:
    """Normalised box of characters [start, end) of one line."""
    page, baseline = _position(line_index)
    return BBox(
        page=page,
        x0=round((MARGIN_X + start * CHAR_W) / PAGE_W, 6),
        y0=round((baseline - ASCENT) / PAGE_H, 6),
        x1=round((MARGIN_X + end * CHAR_W) / PAGE_W, 6),
        y1=round((baseline + DESCENT) / PAGE_H, 6),
    )


def field_boxes(layout: Layout) -> dict[FieldName, BBox | None]:
    """Where each truth value is printed; None for a field the lease doesn't print."""
    out: dict[FieldName, BBox | None] = {}
    for name in FieldName:
        span = layout.spans.get(name)
        out[name] = _box(*span) if span else None
    return out


def page_texts(layout: Layout) -> list[PageText]:
    """The text layer a PDF reader returns: words per page, " " in a line, "\\n" between."""
    pages: list[PageText] = []
    n_pages = (len(layout.lines) - 1) // LINES_PER_PAGE + 1
    for p in range(n_pages):
        lines = layout.lines[p * LINES_PER_PAGE : (p + 1) * LINES_PER_PAGE]
        words: list[Word] = []
        text_lines: list[str] = []
        for row, line in enumerate(lines):
            index = p * LINES_PER_PAGE + row
            line_words: list[str] = []
            col = 0
            for token in line.split(" "):
                if token:
                    box = _box(index, col, col + len(token))
                    words.append(Word(text=token, x0=box.x0, y0=box.y0, x1=box.x1, y1=box.y1))
                    line_words.append(token)
                col += len(token) + 1
            if line_words:
                text_lines.append(" ".join(line_words))
        pages.append(
            PageText(
                page=p + 1, source="pdf_text_layer", text="\n".join(text_lines), words=tuple(words)
            )
        )
    return pages


# ---- PDF --------------------------------------------------------------------------------


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def pdf_bytes(layout: Layout) -> bytes:
    """A minimal PDF 1.4: one Courier font, one content stream per page. Deterministic."""
    n_pages = (len(layout.lines) - 1) // LINES_PER_PAGE + 1
    objects: list[bytes] = []  # objects[i] is object number i + 1

    # 1 catalog, 2 page tree, 3 font; then (page, contents) pairs from object 4.
    page_ids = [4 + 2 * p for p in range(n_pages)]
    kids = " ".join(f"{i} 0 R" for i in page_ids)
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>".encode())
    objects.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>"
    )
    for p in range(n_pages):
        stream_lines = ["BT", f"/F1 {FONT_PT} Tf"]
        for row, line in enumerate(layout.lines[p * LINES_PER_PAGE : (p + 1) * LINES_PER_PAGE]):
            if not line:
                continue
            _, baseline = _position(p * LINES_PER_PAGE + row)
            y = PAGE_H - baseline
            stream_lines.append(f"1 0 0 1 {MARGIN_X:.2f} {y:.2f} Tm ({_escape(line)}) Tj")
        stream_lines.append("ET")
        stream = "\n".join(stream_lines).encode("cp1252")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W:.0f} {PAGE_H:.0f}] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {page_ids[p] + 1} 0 R >>".encode()
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")

    # Write the objects, then the cross-reference table that points at each one.
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n".encode()
    out += f"startxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)
