"""Scan and photo tiers: degrade a clean-tier PDF the way a photocopier or a phone would.

docs/plans/corpus.md "Tiers" (K6) and IMPLEMENTATION_PHASES P4.1.

- **scan**: grey page, a slight tilt (±1.5°), low contrast, speckle noise, toner blur, JPEG
  q=85, written as an image-only PDF at 200 dpi.
- **photo**: the page lying on a desk, shot at an angle (a random homography), lit unevenly,
  framed loosely (page edge visible), slightly blurred, JPEG q 40-80, an image-only PDF at
  150 dpi. One case in ten has a "finger" over a page corner.

Every geometric change is a matrix, and the same matrix moves the ground-truth `field_boxes`:
each box corner is mapped in pixel space and the axis-aligned hull of the four is normalised to
the output image. A box the finger covers, or one pushed out of the frame, is recorded in
`occluded_fields` (the extractor should abstain there, not guess).

The corpus may not import `latch.extraction`, so the page is rasterised here with `pypdfium2`
(it ships its own PDFium and standard fonts, so the pixels do not depend on the machine).
Randomness comes from one `numpy` generator per (seed, base id, tier); PDFs are written with
fixed dates. Same seed -> byte-identical PDFs.
"""

from __future__ import annotations

import hashlib
import io
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

import cv2
import numpy as np
import numpy.typing as npt
import pypdfium2 as pdfium  # type: ignore[import-untyped]  # ships no type information
from PIL import Image

from latch.contracts import BBox, FieldName

Tier = Literal["scan", "photo"]
TIERS: Final[tuple[Tier, ...]] = ("scan", "photo")

SCAN_DPI: Final = 200
PHOTO_DPI: Final = 150
SCAN_MAX_TILT_DEG: Final = 1.5
SCAN_NOISE_SIGMA: Final = 4.0
SCAN_JPEG_Q: Final = 85
PHOTO_CORNER_JITTER: Final = 0.04  # share of the frame each page corner may move
PHOTO_MAX_ROLL_DEG: Final = 3.0  # in-plane rotation folded into the homography
PHOTO_JPEG_Q: Final = (40, 80)
PHOTO_BLUR_SIGMA: Final = (0.5, 1.2)
PHOTO_LIGHT_MIN: Final = (0.6, 0.85)  # the darkest corner of the lighting gradient
OCCLUDER_RATE: Final = 0.10
FIXED_DATE: Final = time.strptime("2025-01-01", "%Y-%m-%d")  # Pillow wants a struct_time

Image8 = npt.NDArray[np.uint8]


@dataclass(frozen=True)
class Degraded:
    """One tier's file and the ground truth moved with it."""

    pdf: bytes
    field_boxes: dict[FieldName, BBox | None]
    occluded_fields: list[FieldName]


def rng_for(seed: int, base_id: str, tier: str) -> np.random.Generator:
    """The generator for one (seed, case, tier). Independent of the clean tier's streams."""
    digest = hashlib.sha256(f"latch-corpus:{seed}:{base_id}:{tier}".encode()).digest()
    return np.random.default_rng(np.random.SeedSequence(int.from_bytes(digest[:16], "big")))


def rasterise(pdf: bytes, dpi: int) -> list[Image8]:
    """Every page of a PDF as an RGB uint8 array at `dpi`."""
    doc = pdfium.PdfDocument(pdf)
    try:
        pages = []
        for i in range(len(doc)):
            bitmap = doc[i].render(scale=dpi / 72)
            pages.append(np.asarray(bitmap.to_pil().convert("RGB"), dtype=np.uint8).copy())
        return pages
    finally:
        doc.close()


# ---- geometry ---------------------------------------------------------------------------


def _corners(box: BBox, w: int, h: int) -> npt.NDArray[np.float64]:
    return np.array(
        [[box.x0 * w, box.y0 * h], [box.x1 * w, box.y0 * h],
         [box.x1 * w, box.y1 * h], [box.x0 * w, box.y1 * h]],
        dtype=np.float64,
    )  # fmt: skip


def move_box(
    box: BBox, matrix: npt.NDArray[np.float64], src: tuple[int, int], dst: tuple[int, int]
) -> BBox | None:
    """`box` (normalised to `src` = (w, h) px) mapped by a 3x3 homography into `dst`.

    Returns the normalised axis-aligned hull, or None when any part of it leaves the frame.
    """
    pts = _corners(box, *src)
    hom = np.hstack([pts, np.ones((4, 1))]) @ matrix.T
    mapped = hom[:, :2] / hom[:, 2:3]
    dw, dh = dst
    x0, y0 = mapped.min(axis=0)
    x1, y1 = mapped.max(axis=0)
    if x0 < 0 or y0 < 0 or x1 > dw or y1 > dh:
        return None
    return BBox(
        page=box.page,
        x0=round(float(x0) / dw, 6),
        y0=round(float(y0) / dh, 6),
        x1=round(float(x1) / dw, 6),
        y1=round(float(y1) / dh, 6),
    )


def _overlaps(a: BBox, b: BBox) -> bool:
    return a.page == b.page and a.x0 < b.x1 and b.x0 < a.x1 and a.y0 < b.y1 and b.y0 < a.y1


# ---- scan -------------------------------------------------------------------------------


def _scan_page(page: Image8, rng: np.random.Generator) -> tuple[Image8, npt.NDArray[np.float64]]:
    """Photocopier look. Returns the grey page and the 3x3 matrix that moved it."""
    grey = cv2.cvtColor(page, cv2.COLOR_RGB2GRAY)
    h, w = grey.shape
    angle = float(rng.uniform(-SCAN_MAX_TILT_DEG, SCAN_MAX_TILT_DEG))
    affine = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    tilted = cv2.warpAffine(
        grey, affine, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT,
        borderValue=245,
    )  # fmt: skip
    noise = rng.normal(0.0, SCAN_NOISE_SIGMA, tilted.shape)
    toned = np.clip(tilted.astype(np.float64) * 0.85 + 30 + noise, 0, 255).astype(np.uint8)
    blurred = np.asarray(cv2.GaussianBlur(toned, (0, 0), 0.5), dtype=np.uint8)
    return blurred, np.vstack([affine, [0.0, 0.0, 1.0]])


# ---- photo ------------------------------------------------------------------------------


def _desk(shape: tuple[int, int], rng: np.random.Generator) -> Image8:
    """A wood-ish desk: a base colour, horizontal grain and noise (RGB)."""
    h, w = shape
    base = np.array(rng.uniform([95, 70, 45], [150, 115, 80]), dtype=np.float64)
    grain = np.sin(np.linspace(0, rng.uniform(20, 60), h))[:, None] * rng.uniform(4, 10)
    desk = base[None, None, :] + grain[..., None] + rng.normal(0, 6, (h, w, 3))
    return np.clip(desk, 0, 255).astype(np.uint8)


def _photo_matrix(
    w: int, h: int, out_w: int, out_h: int, rng: np.random.Generator
) -> npt.NDArray[np.float64]:
    """Page corners -> a jittered, slightly rolled quadrilateral inside the frame."""
    margin_x, margin_y = (out_w - w) / 2, (out_h - h) / 2
    roll = np.deg2rad(rng.uniform(-PHOTO_MAX_ROLL_DEG, PHOTO_MAX_ROLL_DEG))
    cx, cy = out_w / 2, out_h / 2
    rot = np.array([[np.cos(roll), -np.sin(roll)], [np.sin(roll), np.cos(roll)]])
    src = np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float32)
    placed = src + np.array([margin_x, margin_y], dtype=np.float32)
    jitter = rng.uniform(-PHOTO_CORNER_JITTER, PHOTO_CORNER_JITTER, (4, 2)) * [out_w, out_h]
    dst = ((placed - [cx, cy]) @ rot.T + [cx, cy] + jitter).astype(np.float32)
    return cv2.getPerspectiveTransform(src, dst).astype(np.float64)


def _lighting(out_h: int, out_w: int, rng: np.random.Generator) -> npt.NDArray[np.float64]:
    """A linear light gradient in a random direction times a soft vignette, in [0.6, 1]."""
    darkest = rng.uniform(*PHOTO_LIGHT_MIN)
    theta = rng.uniform(0, 2 * np.pi)
    ys, xs = np.mgrid[0:out_h, 0:out_w].astype(np.float64)
    ramp = (xs / out_w - 0.5) * np.cos(theta) + (ys / out_h - 0.5) * np.sin(theta)
    ramp = (ramp - ramp.min()) / max(float(np.ptp(ramp)), 1e-9)
    gradient = darkest + (1.0 - darkest) * ramp
    r = np.hypot(xs / out_w - 0.5, ys / out_h - 0.5) / np.hypot(0.5, 0.5)
    vignette = 1.0 - 0.12 * r**2
    return np.asarray(np.clip(gradient * vignette, 0.6, 1.0))


def _finger(
    frame: tuple[int, int], page: tuple[int, int], matrix: npt.NDArray[np.float64],
    rng: np.random.Generator,
) -> tuple[tuple[int, int], tuple[int, int], float]:  # fmt: skip
    """An ellipse (centre, axes, angle): a thumb holding the page at its left or right edge.

    `frame` and `page` are (w, h) in px: the photo, and the page before the homography.
    """
    out_w, out_h = frame
    w, h = page
    side = int(rng.integers(0, 2))
    edge = np.array([0.0 if side == 0 else float(w), rng.uniform(0.1, 0.6) * h, 1.0])
    p = matrix @ edge
    cx, cy = p[0] / p[2], p[1] / p[2]
    # Reach onto the page, towards its middle, so the thumb covers some page content.
    inward = np.array([out_w / 2 - cx, 0.0])
    inward /= max(float(np.linalg.norm(inward)), 1e-9)
    reach = rng.uniform(0.08, 0.18) * out_w
    centre = (int(cx + inward[0] * reach), int(cy))
    axes = (int(rng.uniform(0.10, 0.16) * out_w), int(rng.uniform(0.05, 0.08) * out_h))
    return centre, axes, float(rng.uniform(-20, 20))


def _ellipse_box(
    centre: tuple[int, int], axes: tuple[int, int], angle: float, size: tuple[int, int], page: int
) -> BBox:
    """The normalised bounding box of a rotated ellipse."""
    a, b = axes
    t = np.deg2rad(angle)
    half_w = np.hypot(a * np.cos(t), b * np.sin(t))
    half_h = np.hypot(a * np.sin(t), b * np.cos(t))
    w, h = size
    return BBox(
        page=page,
        x0=max(0.0, (centre[0] - half_w) / w),
        y0=max(0.0, (centre[1] - half_h) / h),
        x1=min(1.0, (centre[0] + half_w) / w),
        y1=min(1.0, (centre[1] + half_h) / h),
    )


def _photo_page(
    page: Image8, rng: np.random.Generator, *, finger: bool, page_no: int
) -> tuple[Image8, npt.NDArray[np.float64], BBox | None]:
    """Phone-photo look. Returns the RGB frame, the homography and the finger's box."""
    h, w = page.shape[:2]
    out_w, out_h = int(w * rng.uniform(1.18, 1.30)), int(h * rng.uniform(1.12, 1.22))
    matrix = _photo_matrix(w, h, out_w, out_h, rng)
    warped = cv2.warpPerspective(page, matrix, (out_w, out_h), flags=cv2.INTER_LINEAR)
    mask = cv2.warpPerspective(np.full((h, w), 255, np.uint8), matrix, (out_w, out_h))
    frame = np.where(mask[..., None] > 0, warped, _desk((out_h, out_w), rng))
    lit = frame.astype(np.float64) * _lighting(out_h, out_w, rng)[..., None]
    out = np.clip(lit, 0, 255).astype(np.uint8)
    finger_box = None
    if finger:
        centre, axes, angle = _finger((out_w, out_h), (w, h), matrix, rng)
        skin = tuple(int(c) for c in rng.uniform([190, 140, 110], [225, 175, 140]))  # RGB
        cv2.ellipse(out, centre, axes, angle, 0, 360, skin, thickness=-1)
        finger_box = _ellipse_box(centre, axes, angle, (out_w, out_h), page_no)
    sigma = float(rng.uniform(*PHOTO_BLUR_SIGMA))
    blurred = np.asarray(cv2.GaussianBlur(out, (0, 0), sigma), dtype=np.uint8)
    return blurred, matrix, finger_box


# ---- output -----------------------------------------------------------------------------


def image_pdf(images: Sequence[Image8], *, dpi: int, quality: Sequence[int]) -> bytes:
    """An image-only PDF, one JPEG per page, fixed dates: same pixels -> same bytes."""
    jpegs = []
    for img, q in zip(images, quality, strict=True):
        buf = io.BytesIO()
        Image.fromarray(img).save(buf, format="JPEG", quality=int(q), optimize=False)
        jpegs.append(Image.open(io.BytesIO(buf.getvalue())))
    out = io.BytesIO()
    jpegs[0].save(
        out,
        format="PDF",
        save_all=True,
        append_images=jpegs[1:],
        resolution=float(dpi),
        creationDate=FIXED_DATE,
        modDate=FIXED_DATE,
    )
    return out.getvalue()


def degrade(
    pdf: bytes,
    field_boxes: Mapping[FieldName, BBox | None],
    tier: Tier,
    rng: np.random.Generator,
) -> Degraded:
    """The `tier` version of a clean PDF, with its boxes moved and occlusions recorded."""
    dpi = SCAN_DPI if tier == "scan" else PHOTO_DPI
    pages = rasterise(pdf, dpi)
    finger_page = None
    if tier == "photo" and rng.random() < OCCLUDER_RATE:
        finger_page = int(rng.integers(1, len(pages) + 1))
    images: list[Image8] = []
    moves: list[tuple[npt.NDArray[np.float64], tuple[int, int], tuple[int, int]]] = []
    fingers: list[BBox] = []
    quality: list[int] = []
    for number, page in enumerate(pages, start=1):
        src = (page.shape[1], page.shape[0])
        if tier == "scan":
            img, matrix = _scan_page(page, rng)
            quality.append(SCAN_JPEG_Q)
        else:
            img, matrix, finger = _photo_page(
                page, rng, finger=number == finger_page, page_no=number
            )
            if finger is not None:
                fingers.append(finger)
            quality.append(int(rng.integers(PHOTO_JPEG_Q[0], PHOTO_JPEG_Q[1] + 1)))
        images.append(img)
        moves.append((matrix, src, (img.shape[1], img.shape[0])))

    boxes: dict[FieldName, BBox | None] = {}
    occluded: list[FieldName] = []
    for name in FieldName:
        box = field_boxes.get(name)
        if box is None:
            boxes[name] = None
            continue
        matrix, src, dst = moves[box.page - 1]
        moved = move_box(box, matrix, src, dst)
        if moved is None:  # pushed out of the frame
            boxes[name] = None
            occluded.append(name)
            continue
        boxes[name] = moved
        if any(_overlaps(moved, f) for f in fingers):
            occluded.append(name)
    return Degraded(
        pdf=image_pdf(images, dpi=dpi, quality=quality),
        field_boxes=boxes,
        occluded_fields=occluded,
    )


__all__ = ["TIERS", "Degraded", "Tier", "degrade", "image_pdf", "move_box", "rasterise", "rng_for"]
