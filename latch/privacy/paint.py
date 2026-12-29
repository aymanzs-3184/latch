"""Paint the redactions onto the page images. See docs/plans/privacy.md "paint.py".

The pipeline sends only painted images to the VLM and stores only painted images under
`derived/`, so this is the image half of the trust boundary.

**Deterministic output.** The pixels are copied into a fresh image before saving, which
drops every ancillary chunk of the input (text chunks, EXIF, ICC profile, timestamps), and the
PNG is written at a fixed compression level. Same input -> same bytes, so extraction
cassettes keyed on the painted image still hit.
"""

from __future__ import annotations

import io
import math
from collections.abc import Sequence
from typing import Final

from PIL import Image, ImageDraw

from latch.contracts import RedactionResult

COMPRESS_LEVEL: Final = 6
# Modes painted as-is; anything else (palette, 16-bit, CMYK…) is converted to RGB first.
_KEEP_MODES: Final = frozenset({"1", "L", "RGB", "RGBA"})
_BLACK: Final[dict[str, int | tuple[int, ...]]] = {
    "1": 0,
    "L": 0,
    "RGB": (0, 0, 0),
    "RGBA": (0, 0, 0, 255),
}


def paint(
    images_png: Sequence[bytes], result: RedactionResult, *, pad_px: int = 2
) -> tuple[bytes, ...]:
    """Solid black rectangles over every span box on its page.

    `images_png[i]` is the image of `result.pages[i]` (same order and length, as in
    `RenderedDocument`). Boxes are normalised [0, 1] page coordinates; each is grown by
    `pad_px` pixels on every side so anti-aliased glyph edges are covered too.
    """
    if len(images_png) != len(result.pages):
        raise ValueError(f"{len(images_png)} images for {len(result.pages)} pages")
    index = {page.page: i for i, page in enumerate(result.pages)}
    boxes: list[list[tuple[float, float, float, float]]] = [[] for _ in images_png]
    for span in result.spans:
        i = index.get(span.page)
        if i is None:
            raise ValueError(f"span on page {span.page}, which is not in the result")
        boxes[i].extend((b.x0, b.y0, b.x1, b.y1) for b in span.boxes)
    return tuple(
        _paint_one(png, page_boxes, pad_px)
        for png, page_boxes in zip(images_png, boxes, strict=True)
    )


def _paint_one(
    png: bytes, boxes: Sequence[tuple[float, float, float, float]], pad_px: int
) -> bytes:
    with Image.open(io.BytesIO(png)) as src:
        src.load()
        img = src if src.mode in _KEEP_MODES else src.convert("RGB")
        # A fresh image carries no metadata from the upload.
        clean = Image.frombytes(img.mode, img.size, img.tobytes())
    width, height = clean.size
    draw = ImageDraw.Draw(clean)
    for x0, y0, x1, y1 in boxes:
        left = max(0, int(x0 * width) - pad_px)
        top = max(0, int(y0 * height) - pad_px)
        right = min(width - 1, math.ceil(x1 * width) + pad_px)
        bottom = min(height - 1, math.ceil(y1 * height) + pad_px)
        draw.rectangle((left, top, right, bottom), fill=_BLACK[clean.mode])
    out = io.BytesIO()
    clean.save(out, format="PNG", compress_level=COMPRESS_LEVEL)
    return out.getvalue()


__all__ = ["paint"]
