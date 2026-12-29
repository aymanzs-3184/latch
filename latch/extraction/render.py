"""File bytes → normalised page PNGs. Every later stage (OCR, model, review crops) uses
these images, so all bounding boxes share one coordinate system.

Output must be deterministic: same input bytes → byte-identical PNGs.
"""

import io
import logging
from dataclasses import dataclass

import cv2
import numpy as np
import pypdfium2 as pdfium  # type: ignore[import-untyped]  # ships no type information
from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

from .errors import UnreadableDocument

log = logging.getLogger(__name__)
register_heif_opener()

PDF = "application/pdf"
IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/heic"})
_MIN_QUAD_AREA = 0.30  # dewarp only when the page covers ≥ 30% of the photo


@dataclass(frozen=True)
class RenderedPages:
    images_png: tuple[bytes, ...]
    sizes: tuple[tuple[int, int], ...]  # (w, h) px


def render(
    data: bytes, content_type: str, *, dpi: int = 200, max_side: int = 2000, max_pages: int = 20
) -> RenderedPages:
    """Render a PDF (every page, at `dpi`) or a photo (one page, EXIF-rotated, dewarped,
    longest side ≤ `max_side` px) to RGB PNGs.

    Raises UnreadableDocument("too_many_pages" | "corrupt_pdf" | "corrupt_image" |
    "unsupported_type").
    """
    if content_type == PDF:
        imgs = _render_pdf(data, dpi=dpi, max_pages=max_pages)
    elif content_type in IMAGE_TYPES:
        imgs = [_render_photo(data, max_side=max_side)]
    else:
        raise UnreadableDocument("unsupported_type")
    return RenderedPages(
        images_png=tuple(to_png(i) for i in imgs), sizes=tuple(i.size for i in imgs)
    )


def to_png(img: Image.Image) -> bytes:
    """Deterministic PNG: no metadata, fixed compression."""
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=False, compress_level=6)
    return buf.getvalue()


def _render_pdf(data: bytes, *, dpi: int, max_pages: int) -> list[Image.Image]:
    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as e:
        raise UnreadableDocument("corrupt_pdf") from e
    try:
        pdf.init_forms()  # draw values typed into fillable-form fields onto the page image
        if len(pdf) == 0:
            raise UnreadableDocument("corrupt_pdf")
        if len(pdf) > max_pages:
            raise UnreadableDocument("too_many_pages")
        return [pdf[i].render(scale=dpi / 72).to_pil().convert("RGB") for i in range(len(pdf))]
    finally:
        pdf.close()


def _render_photo(data: bytes, *, max_side: int) -> Image.Image:
    try:
        with Image.open(io.BytesIO(data)) as raw:
            img = ImageOps.exif_transpose(raw).convert("RGB")  # phones store rotation in EXIF
    except (UnidentifiedImageError, OSError, ValueError) as e:
        raise UnreadableDocument("corrupt_image") from e
    img = dewarp_page(img)
    if max(img.size) > max_side:
        scale = max_side / max(img.size)
        img = img.resize(
            (round(img.width * scale), round(img.height * scale)), Image.Resampling.LANCZOS
        )
    return img


def dewarp_page(img: Image.Image) -> Image.Image:
    """Flatten a photographed page to a rectangle. If no convincing 4-corner page outline
    covering ≥ 30% of the frame is found, return the input unchanged (never make it worse)."""
    rgb = np.asarray(img)
    grey = cv2.GaussianBlur(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), (5, 5), 0)
    edges = cv2.dilate(cv2.Canny(grey, 50, 150), np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    frame_area = img.width * img.height
    for c in sorted(contours, key=cv2.contourArea, reverse=True)[:5]:
        if cv2.contourArea(c) < _MIN_QUAD_AREA * frame_area:
            break
        quad = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, closed=True), closed=True)
        if len(quad) == 4:  # noqa: PLR2004 — a page has four corners
            return _warp(rgb, quad.reshape(4, 2).astype(np.float32))
    return img


def _warp(rgb: np.ndarray, pts: np.ndarray) -> Image.Image:
    s, d = pts.sum(axis=1), np.diff(pts, axis=1).ravel()
    tl, br, tr, bl = pts[s.argmin()], pts[s.argmax()], pts[d.argmin()], pts[d.argmax()]
    w = round(max(np.linalg.norm(br - bl), np.linalg.norm(tr - tl)))
    h = round(max(np.linalg.norm(tr - br), np.linalg.norm(tl - bl)))
    src = np.array([tl, tr, br, bl], dtype=np.float32)
    dst = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
    warped = cv2.warpPerspective(rgb, cv2.getPerspectiveTransform(src, dst), (w, h))
    log.info("dewarped", extra={"w": w, "h": h})
    return Image.fromarray(warped)
