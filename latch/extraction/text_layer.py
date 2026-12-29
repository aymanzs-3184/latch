"""Page images + a text layer with word boxes, for every upload.

- PDF page with real text → pdfplumber words (+ values typed into fillable form fields,
  which live in widget annotations, not the page content), `source="pdf_text_layer"`.
- Photo, or a PDF page with < 50 non-space chars (a scan) → tesseract, `source="ocr"`.
- Word (.docx) → converted to PDF first (`convert.py`), then read as a PDF.

`PageText.text` joins words with " " inside a line and "\n" between lines, and `words`
is in the same order. `locate.py` relies on that exact rule.

PDF words also carry two layout hints for the segmenter: `bold` (from the font name) and
`paragraph` (from a tagged PDF's structure tree, which a converted .docx has).
"""

import io
import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Any

import anyio
import cv2
import numpy as np
import pdfplumber
import pytesseract  # type: ignore[import-untyped]  # ships no type information
from pdfminer.data_structures import NumberTree
from pdfminer.pdftypes import PDFObjRef, resolve1
from pdfminer.psparser import PSLiteral
from PIL import Image

from latch.config.extraction import ExtractionSettings
from latch.contracts import DocumentRef, PageText, RenderedDocument, Word

from .convert import DOCX, docx_to_pdf
from .errors import UnreadableDocument
from .render import PDF, render

log = logging.getLogger(__name__)

MIN_TEXT_CHARS = 50  # fewer non-space chars than this on a PDF page → treat as scanned
_LINE_TOL = 0.006  # words whose tops differ by < 0.6% of page height share a line
_MAX_DESKEW_DEG = 10.0
_MIN_DESKEW_DEG = 0.3

# "Arial-BoldMT", "ABCDEF+Calibri-Bold", "Helvetica-Black"
_BOLD_FONT = re.compile(r"bold|black|heavy|demi", re.IGNORECASE)
# Structure types that sit inside a paragraph. A word tagged with one of these belongs to
# the paragraph above it.
_INLINE_TYPES = {"Span", "Link", "Quote", "Code", "Reference", "Note", "Annot", "Form"}
_MAX_STRUCT_DEPTH = 32  # bounded walk up the structure tree (a broken file can loop)


@dataclass(frozen=True)
class _Box:
    """A word with normalised [0,1] coords, origin top-left (same as contracts.Word)."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    bold: bool = False
    paragraph: int | None = None


class TextLayer:
    """Implements TextLayerReader."""

    def __init__(self, s: ExtractionSettings) -> None:
        self.s = s
        if s.tesseract_cmd:  # e.g. Windows installs to Program Files, off PATH
            pytesseract.pytesseract.tesseract_cmd = s.tesseract_cmd

    async def read(self, doc: DocumentRef, data: bytes) -> RenderedDocument:
        return await anyio.to_thread.run_sync(self._read_sync, doc, data)

    def _read_sync(self, doc: DocumentRef, data: bytes) -> RenderedDocument:
        content_type = doc.content_type
        if content_type == DOCX:
            # Word lease: convert once, then it is just a PDF to every step below
            data = docx_to_pdf(
                data, url=self.s.docx_converter_url, timeout_s=self.s.docx_convert_timeout_s
            )
            content_type = PDF
        rendered = render(data, content_type, dpi=self.s.render_dpi)
        if content_type == PDF:
            pages = self._pdf_pages(data, rendered.images_png)
        else:
            pages = [self._ocr_page(1, rendered.images_png[0])]
        log.info(
            "text_layer_read",
            extra={
                "document_id": str(doc.document_id),
                "pages": len(pages),
                "sources": [p.source for p in pages],
            },
        )
        return RenderedDocument(pages=tuple(pages), page_images_png=rendered.images_png)

    def _pdf_pages(self, data: bytes, images: Sequence[bytes]) -> list[PageText]:
        out: list[PageText] = []
        try:
            pdf = pdfplumber.open(io.BytesIO(data))
        except Exception as e:  # pdfminer raises a zoo of types on broken files
            raise UnreadableDocument("corrupt_pdf") from e
        with pdf:
            for i, page in enumerate(pdf.pages):
                paragraphs = _paragraph_ids(pdf, page)
                boxes = [*_plumber_words(page, paragraphs), *_form_field_words(page)]
                n_chars = sum(len(b.text) for b in boxes)
                if n_chars < MIN_TEXT_CHARS:
                    out.append(self._ocr_page(i + 1, images[i]))
                else:
                    out.append(_page_text(i + 1, "pdf_text_layer", _lines(boxes)))
        return out

    def _ocr_page(self, page_no: int, png: bytes) -> PageText:
        with Image.open(io.BytesIO(png)) as img:
            rgb = np.asarray(img.convert("RGB"))
        try:
            lines, mean_conf = _ocr(rgb, lang=self.s.tesseract_lang)
        except pytesseract.TesseractNotFoundError:
            # Degrade to "no text": every value then fails the text check and is capped
            # below the gate, so the student confirms it. Safe, but log it loudly.
            log.warning("ocr_unavailable", extra={"page": page_no})
            lines, mean_conf = [], None
        return _page_text(page_no, "ocr", lines, ocr_mean_conf=mean_conf)


# --- pdfplumber ---------------------------------------------------------------------


def _plumber_words(
    page: Any,  # noqa: ANN401 — pdfplumber is untyped
    paragraphs: dict[int, int],
) -> list[_Box]:
    """Words with their layout hints. `paragraphs` maps a marked-content id to a paragraph
    id (see _paragraph_ids); it is empty for an untagged PDF."""
    w, h = float(page.width), float(page.height)
    out: list[_Box] = []
    words = page.extract_words(use_text_flow=True, keep_blank_chars=False, return_chars=True)
    for wd in words:
        if not wd["text"].strip():
            continue
        chars = [c for c in wd["chars"] if c["text"].strip()]
        mcid = chars[0].get("mcid") if chars else None
        box = _norm(wd["text"], (wd["x0"], wd["top"], wd["x1"], wd["bottom"]), (w, h))
        out.append(
            replace(
                box,
                bold=bool(chars) and all(_BOLD_FONT.search(c["fontname"]) for c in chars),
                paragraph=paragraphs.get(mcid) if mcid is not None else None,
            )
        )
    return out


# --- tagged-PDF structure -----------------------------------------------------------


def _paragraph_ids(pdf: Any, page: Any) -> dict[int, int]:  # noqa: ANN401
    """Marked-content id → paragraph id for one page of a tagged PDF; {} if untagged.

    A tagged PDF (LibreOffice's PDF/UA export of a .docx, Word's own PDF export) has a
    structure tree whose leaves are the page's marked-content ids. The page's entry in
    the ParentTree lists, for each mcid, the structure element that holds it. The id we
    return is that element's PDF object number, so it is the same on every page a
    paragraph spans and different for every other paragraph.
    """
    try:
        root = resolve1(pdf.doc.catalog.get("StructTreeRoot"))
        key = page.page_obj.attrs.get("StructParents")
        if not isinstance(root, dict) or key is None or root.get("ParentTree") is None:
            return {}
        parents = None
        for num, value in NumberTree(resolve1(root["ParentTree"])).values:
            if num == key:
                parents = resolve1(value)
                break
        if not isinstance(parents, list):
            return {}
        role_map = resolve1(root.get("RoleMap")) or {}
        out: dict[int, int] = {}
        for mcid, ref in enumerate(parents):
            paragraph = _paragraph_of(ref, role_map)
            if paragraph is not None:
                out[mcid] = paragraph
        return out
    except Exception:  # a malformed tree only costs us the hint, never the page
        log.info("struct_tree_unreadable", extra={"page": page.page_number})
        return {}


def _paragraph_of(ref: object, role_map: dict[str, Any]) -> int | None:
    """The object number of the paragraph-level element above a structure element.

    Walks up from the element: a list item (LI) wins, so a list number and its text stay
    one paragraph; otherwise the first element that isn't inline (Span, Link, ...).
    """
    chain: list[tuple[int, str | None]] = []  # (object number, type), innermost first
    for _ in range(_MAX_STRUCT_DEPTH):
        if not isinstance(ref, PDFObjRef):
            break
        node = resolve1(ref)
        if not isinstance(node, dict) or "ParentTree" in node:  # reached the root
            break
        kind = _name(node.get("S"))
        mapped = role_map.get(kind) if kind is not None else None
        chain.append((ref.objid, _name(mapped) or kind))
        ref = node.get("P")

    for objid, kind in chain:
        if kind == "LI":
            return objid
        if kind == "L":  # left the list without passing an item
            break
    for objid, kind in chain:
        if kind not in _INLINE_TYPES:
            return objid
    return chain[0][0] if chain else None


def _form_field_words(page: Any) -> list[_Box]:  # noqa: ANN401
    """Text typed into fillable-PDF fields. Checkboxes are skipped: a tick isn't text, and
    the model sees it on the rendered page image."""
    w, h = float(page.width), float(page.height)
    out: list[_Box] = []
    for a in page.annots or ():
        data = a.get("data") or {}
        if _name(data.get("Subtype")) != "Widget":
            continue
        value = _field_value(data)
        if not value:
            continue
        out.extend(_spread(value, (a["x0"], a["top"], a["x1"], a["bottom"]), (w, h)))
    return out


def _field_value(data: dict[str, Any]) -> str | None:
    node: dict[str, Any] | None = data
    for _ in range(5):  # V may sit on a parent field; bounded walk up the tree
        if node is None:
            return None
        v = resolve1(node.get("V"))
        if v is not None:
            if isinstance(v, PSLiteral):  # checkbox / radio state name, e.g. /Yes, /Off
                return None
            if isinstance(v, bytes):
                return _decode_pdf_string(v).strip() or None
            if isinstance(v, str):
                return v.strip() or None
            return None
        parent = resolve1(node.get("Parent"))
        node = parent if isinstance(parent, dict) else None
    return None


def _decode_pdf_string(b: bytes) -> str:
    if b.startswith(b"\xfe\xff"):
        return b[2:].decode("utf-16-be", errors="replace")
    return b.decode("latin-1")


def _name(v: object) -> str | None:
    v = resolve1(v)
    if not isinstance(v, PSLiteral):
        return None
    return v.name if isinstance(v.name, str) else v.name.decode("latin-1")


Rect = tuple[float, float, float, float]  # x0, top, x1, bottom in source units
Size = tuple[float, float]  # width, height in the same units


def _spread(value: str, rect: Rect, size: Size) -> list[_Box]:
    """Split a field value into words, apportioning the field box by character count."""
    x0, top, x1, bottom = rect
    tokens = value.split()
    total = sum(len(t) for t in tokens) + len(tokens) - 1
    out, cursor = [], 0
    for t in tokens:
        a = x0 + (x1 - x0) * cursor / total
        b = x0 + (x1 - x0) * (cursor + len(t)) / total
        out.append(_norm(t, (a, top, b, bottom), size))
        cursor += len(t) + 1
    return out


def _norm(text: str, rect: Rect, size: Size) -> _Box:
    """Scale a (x0, top, x1, bottom) rect to [0,1] page coordinates, clamped."""
    (x0, top, x1, bottom), (w, h) = rect, size

    def c(v: float) -> float:
        return min(max(v, 0.0), 1.0)

    return _Box(text, c(x0 / w), c(top / h), c(x1 / w), c(bottom / h))


def _lines(boxes: Iterable[_Box]) -> list[list[_Box]]:
    """Cluster by top edge, then left-to-right. Deterministic."""
    lines: list[list[_Box]] = []
    for b in sorted(boxes, key=lambda b: (b.y0, b.x0)):
        if lines and abs(b.y0 - lines[-1][0].y0) < _LINE_TOL:
            lines[-1].append(b)
        else:
            lines.append([b])
    return [sorted(line, key=lambda b: b.x0) for line in lines]


def _page_text(
    page_no: int,
    source: str,
    lines: list[list[_Box]],
    *,
    ocr_mean_conf: float | None = None,
) -> PageText:
    """`lines` already grouped: by top edge for a PDF text layer, by tesseract for OCR."""
    words = tuple(
        Word(text=b.text, x0=b.x0, y0=b.y0, x1=b.x1, y1=b.y1, bold=b.bold, paragraph=b.paragraph)
        for ln in lines
        for b in ln
    )
    text = "\n".join(" ".join(b.text for b in ln) for ln in lines)
    return PageText.model_validate(
        {
            "page": page_no,
            "source": source,
            "text": text,
            "words": words,
            "ocr_mean_conf": ocr_mean_conf,
        }
    )


# --- OCR ------------------------------------------------------------------------------


def _ocr(rgb: np.ndarray, *, lang: str) -> tuple[list[list[_Box]], float | None]:
    """Tesseract lines of words in the RENDERED image's coordinates, plus mean confidence.

    Lines are tesseract's (block, par, line), found on the deskewed image. Don't regroup
    them by top edge: mapped back onto a tilted page, one line's words sit at different
    heights, and regrouping cuts the line into interleaved pieces.
    """
    h, w = rgb.shape[:2]
    grey = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    binary = cv2.adaptiveThreshold(
        grey, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 15
    )
    angle = _skew_angle(binary)
    to_orig: np.ndarray | None = None
    if _MIN_DESKEW_DEG <= abs(angle) <= _MAX_DESKEW_DEG:
        m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
        binary = cv2.warpAffine(binary, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=255)
        to_orig = cv2.invertAffineTransform(m)
    d = pytesseract.image_to_data(
        binary, lang=lang, config="--psm 3", output_type=pytesseract.Output.DICT
    )
    by_line: dict[tuple[int, int, int], list[_Box]] = {}
    confs: list[float] = []
    for i, txt in enumerate(d["text"]):
        conf = float(d["conf"][i])
        if conf < 0 or not txt.strip():
            continue
        x, y, bw, bh = d["left"][i], d["top"][i], d["width"][i], d["height"][i]
        x0, y0, x1, y1 = _unrotate(to_orig, x, y, x + bw, y + bh)
        key = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        by_line.setdefault(key, []).append(_norm(txt.strip(), (x0, y0, x1, y1), (w, h)))
        confs.append(conf)
    lines = [sorted(by_line[k], key=lambda b: b.x0) for k in sorted(by_line)]
    return lines, (round(sum(confs) / len(confs), 2) if confs else None)


def _skew_angle(binary: np.ndarray) -> float:
    """Degrees to rotate (counter-clockwise, cv2 convention) so text lines are level."""
    pts = cv2.findNonZero(255 - binary)
    if pts is None or len(pts) < 100:  # noqa: PLR2004 — too little ink to estimate
        return 0.0
    a = float(cv2.minAreaRect(pts)[-1])
    # OpenCV's angle range differs across versions ([-90, 0) vs (0, 90]) and swaps with the
    # rect's width/height; every answer is correct modulo 90. Fold to (-45, 45].
    return ((a + 45) % 90) - 45


def _unrotate(
    inv: np.ndarray | None, x0: float, y0: float, x1: float, y1: float
) -> tuple[float, float, float, float]:
    if inv is None:
        return x0, y0, x1, y1
    corners = np.array([[x0, y0, 1], [x1, y0, 1], [x1, y1, 1], [x0, y1, 1]], dtype=np.float64)
    mapped = corners @ inv.T
    return (
        float(mapped[:, 0].min()),
        float(mapped[:, 1].min()),
        float(mapped[:, 0].max()),
        float(mapped[:, 1].max()),
    )
