"""Tiny hand-rolled PDF writer for synthetic test documents (no PII, no extra dependency).

Supports: text lines in Helvetica or Helvetica-Bold, blank (scan-like) pages, fillable text
fields whose value lives only in a widget annotation (/V), as in an unflattened Form 1, and
a structure tree (a tagged PDF, like LibreOffice's export of a .docx).
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

PAGE_W, PAGE_H = 595, 842  # A4 in points


@dataclass
class Field:
    name: str
    value: str
    rect: tuple[float, float, float, float]  # x0, y0, x1, y1 in PDF units (origin bottom-left)


@dataclass
class Line:
    """A line with layout. `tags` is its structure path, outermost first, as (key, type):
    (("l", "L"), ("li1", "LI"), ("p1", "P")). The same key is the same structure element,
    on any page. No tags = untagged text."""

    text: str
    bold: bool = False
    tags: tuple[tuple[str, str], ...] = ()


@dataclass
class Page:
    lines: Sequence[str | Line] = field(default_factory=list)  # top-down from y=800, 14pt apart
    fields: list[Field] = field(default_factory=list)


class _StructTree:
    """Builds a tagged PDF's structure tree as tagged lines are drawn."""

    def __init__(self, add: Callable[[bytes], int]) -> None:
        self.add = add
        self.ids: dict[str, int] = {}  # element key -> object number
        self.types: dict[str, str] = {}
        self.parent: dict[str, str | None] = {}
        self.kids: dict[str, list[str]] = {}  # child element refs and marked-content refs
        self.top: list[str] = []
        self.parent_tree: list[str] = []  # "<n> [<element ref for each mcid on page n>]"
        self.page_mcids: list[str] = []  # owning element key for each mcid on this page

    def tag(self, line: Line, page_id: int) -> str:
        """Content-stream operator wrapping one line as marked content."""
        for i, (key, kind) in enumerate(line.tags):
            if key in self.ids:
                continue
            parent = line.tags[i - 1][0] if i else None
            self.ids[key], self.types[key], self.parent[key] = self.add(b""), kind, parent
            self.kids[key] = []
            if parent is None:
                self.top.append(key)
            else:
                self.kids[parent].append(f"{self.ids[key]} 0 R")
        inner, kind = line.tags[-1]
        mcid = len(self.page_mcids)
        self.kids[inner].append(f"<< /Type /MCR /Pg {page_id} 0 R /MCID {mcid} >>")
        self.page_mcids.append(inner)
        return f"/{kind} << /MCID {mcid} >> BDC"

    def end_page(self) -> str:
        """The page's /StructParents entry ('' for an untagged page)."""
        if not self.page_mcids:
            return ""
        n = len(self.parent_tree)
        refs = " ".join(f"{self.ids[k]} 0 R" for k in self.page_mcids)
        self.parent_tree.append(f"{n} [{refs}]")
        self.page_mcids = []
        return f" /StructParents {n}"

    def finish(self, objs: list[bytes]) -> str:
        """Write the element objects and the root; the catalog entries ('' if untagged)."""
        if not self.ids:
            return ""
        root = self.add(b"")
        for key, obj in self.ids.items():
            parent = self.parent[key]
            parent_ref = f"{root if parent is None else self.ids[parent]} 0 R"
            objs[obj - 1] = (
                f"<< /Type /StructElem /S /{self.types[key]} /P {parent_ref} "
                f"/K [{' '.join(self.kids[key])}] >>"
            ).encode("latin-1")
        top = " ".join(f"{self.ids[k]} 0 R" for k in self.top)
        objs[root - 1] = (
            f"<< /Type /StructTreeRoot /K [{top}] "
            f"/ParentTree << /Nums [{' '.join(self.parent_tree)}] >> >>"
        ).encode("latin-1")
        return f" /StructTreeRoot {root} 0 R /MarkInfo << /Marked true >>"


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_pdf(pages: list[Page]) -> bytes:
    objs: list[bytes] = []  # objs[i] is object number i+1

    def add(body: bytes) -> int:
        objs.append(body)
        return len(objs)

    catalog = add(b"")  # placeholder, filled at the end
    pages_obj = add(b"")
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    bold_font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>")
    page_ids: list[int] = []
    field_ids: list[int] = []
    tree = _StructTree(add)
    for p in pages:
        page_id = add(b"")
        ops = ["BT"]
        y = 800
        for raw in p.lines:
            line = raw if isinstance(raw, Line) else Line(raw)
            draw = f"/{'F2' if line.bold else 'F1'} 11 Tf 1 0 0 1 50 {y} Tm ({_esc(line.text)}) Tj"
            ops.append(f"{tree.tag(line, page_id)} {draw} EMC" if line.tags else draw)
            y -= 14
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1")
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        struct_parents = tree.end_page()
        widget_ids = []
        for f in p.fields:
            x0, y0, x1, y1 = f.rect
            widget_ids.append(
                add(
                    (
                        f"<< /Type /Annot /Subtype /Widget /FT /Tx /T ({_esc(f.name)}) "
                        f"/V ({_esc(f.value)}) /Rect [{x0} {y0} {x1} {y1}] /P {page_id} 0 R "
                        f"/DA (/F1 11 Tf 0 g) /F 4 >>"
                    ).encode("latin-1")
                )
            )
        field_ids += widget_ids
        annots = " ".join(f"{i} 0 R" for i in widget_ids)
        objs[page_id - 1] = (
            f"<< /Type /Page /Parent {pages_obj} 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] "
            f"/Resources << /Font << /F1 {font} 0 R /F2 {bold_font} 0 R >> >> "
            f"/Contents {content} 0 R /Annots [{annots}]{struct_parents} >>"
        ).encode("latin-1")
        page_ids.append(page_id)

    kids = " ".join(f"{i} 0 R" for i in page_ids)
    objs[pages_obj - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode()
    acro = ""
    if field_ids:
        fl = " ".join(f"{i} 0 R" for i in field_ids)
        acro = f" /AcroForm << /Fields [{fl}] /NeedAppearances true /DA (/F1 11 Tf 0 g) >>"
    tagged = tree.finish(objs)
    objs[catalog - 1] = f"<< /Type /Catalog /Pages {pages_obj} 0 R{acro}{tagged} >>".encode()

    out = bytearray(b"%PDF-1.7\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objs) + 1,
        catalog,
        xref,
    )
    return bytes(out)


LEASE_LINES = [
    "RESIDENTIAL RENTAL AGREEMENT - Form 1 (SYNTHETIC TEST DOCUMENT)",
    "Residential Tenancies Act 1997 (Vic) section 26(1)",
    "Date of agreement: 1 March 2024",
    "4. Fixed term agreement. Start date: 15/03/2024 End date: 14/03/2025",
    "5. Rent: $2,686.67 per calendar month, payable in advance",
    "6. Bond: $3,500.00 to be lodged with the RTBA",
]
