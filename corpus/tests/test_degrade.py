"""Scan and photo tiers (P4.1): deterministic, image-only, and the boxes move with the page."""

from pathlib import Path

import numpy as np
import pdfplumber
import pytest

from corpus import degrade, generate
from corpus.inject import load_bank
from corpus.oracle import Oracle
from corpus.schema import ManifestCase
from latch.contracts import BBox, FieldName


@pytest.fixture(scope="module")
def clean(tmp_path_factory: pytest.TempPathFactory) -> tuple[ManifestCase, Path]:
    out = tmp_path_factory.mktemp("clean")
    return generate.build_case(3, generate.DEFAULT_SEED, Oracle(), load_bank(), out), out


def _ink(pdf: bytes, box: BBox, dpi: int) -> float:
    """Mean darkness (0 white .. 255 black) inside a normalised box of one page."""
    page = degrade.rasterise(pdf, dpi)[box.page - 1].mean(axis=2)
    h, w = page.shape
    region = page[int(box.y0 * h) : int(box.y1 * h) + 1, int(box.x0 * w) : int(box.x1 * w) + 1]
    return float(255 - region.mean())


def _band_around(box: BBox) -> BBox:
    """A same-height strip just below the box: blank paper between two printed lines."""
    height = box.y1 - box.y0
    return BBox(
        page=box.page, x0=box.x0, y0=box.y1 + 0.2 * height, x1=box.x1, y1=box.y1 + 0.4 * height
    )


@pytest.mark.parametrize("tier", degrade.TIERS)
def test_same_seed_same_bytes(tier: degrade.Tier, clean: tuple[ManifestCase, Path]) -> None:
    case, out = clean
    pdf = (out / case.document).read_bytes()
    a = degrade.degrade(pdf, case.field_boxes, tier, degrade.rng_for(7, case.base_id, tier))
    b = degrade.degrade(pdf, case.field_boxes, tier, degrade.rng_for(7, case.base_id, tier))
    assert a.pdf == b.pdf
    assert a.field_boxes == b.field_boxes
    other = degrade.degrade(pdf, case.field_boxes, tier, degrade.rng_for(8, case.base_id, tier))
    assert other.pdf != a.pdf


@pytest.mark.parametrize("tier", degrade.TIERS)
def test_tier_is_image_only_with_the_same_pages(
    tier: degrade.Tier, clean: tuple[ManifestCase, Path], tmp_path: Path
) -> None:
    case, out = clean
    built = generate.build_tier(case, tier, out)
    data = (out / built.document).read_bytes()
    with pdfplumber.open(out / built.document) as pdf:
        assert all(len(p.extract_text() or "") < 50 for p in pdf.pages)  # the scan threshold
        n_pages = len(pdf.pages)
    with pdfplumber.open(out / case.document) as pdf:
        assert n_pages == len(pdf.pages)
    assert built.tier == tier and built.case_id == f"{case.base_id}-{tier}"
    assert built.truth_fields == case.truth_fields
    assert built.expected_rules == case.expected_rules
    assert built.document_sha256 != case.document_sha256
    assert data.startswith(b"%PDF")


@pytest.mark.parametrize("tier", degrade.TIERS)
def test_moved_boxes_still_cover_the_printed_value(
    tier: degrade.Tier, clean: tuple[ManifestCase, Path]
) -> None:
    """Ink inside each moved box, paper just outside it: the box followed the text."""
    case, out = clean
    pdf = (out / case.document).read_bytes()
    result = degrade.degrade(pdf, case.field_boxes, tier, degrade.rng_for(7, case.base_id, tier))
    dpi = degrade.SCAN_DPI if tier == "scan" else degrade.PHOTO_DPI
    checked = 0
    for name, box in result.field_boxes.items():
        if box is None or name in result.occluded_fields:
            continue
        assert 0 <= box.x0 < box.x1 <= 1 and 0 <= box.y0 < box.y1 <= 1
        inside, below = _ink(result.pdf, box, dpi), _ink(result.pdf, _band_around(box), dpi)
        assert inside > below + 10, (name, inside, below)
        checked += 1
    assert checked >= 4


def test_untilted_scan_keeps_the_clean_boxes() -> None:
    box = BBox(page=1, x0=0.25, y0=0.30, x1=0.40, y1=0.32)
    identity = np.eye(3)
    moved = degrade.move_box(box, identity, (1654, 2339), (1654, 2339))
    assert moved is not None
    assert (moved.x0, moved.y0, moved.x1, moved.y1) == pytest.approx((0.25, 0.30, 0.40, 0.32))


def test_a_box_pushed_out_of_the_frame_is_none() -> None:
    box = BBox(page=1, x0=0.9, y0=0.1, x1=0.99, y1=0.12)
    shift = np.array([[1.0, 0.0, 200.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
    assert degrade.move_box(box, shift, (1000, 1000), (1000, 1000)) is None


def test_a_finger_over_a_field_marks_it_occluded(
    clean: tuple[ManifestCase, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a finger on every photo, some seeds cover a field and record exactly those."""
    case, out = clean
    pdf = (out / case.document).read_bytes()
    monkeypatch.setattr(degrade, "OCCLUDER_RATE", 1.0)
    occluded: set[FieldName] = set()
    for i in range(20):
        r = degrade.degrade(pdf, case.field_boxes, "photo", degrade.rng_for(7, f"f{i}", "photo"))
        assert set(r.occluded_fields) <= {n for n, b in case.field_boxes.items() if b}
        occluded |= set(r.occluded_fields)
    assert occluded, "no finger ever covered a field in 20 tries"


def test_clean_cases_are_untouched_by_the_tiers(
    clean: tuple[ManifestCase, Path], tmp_path: Path
) -> None:
    """Building tiers must not move the clean tier's bytes (seed 7 stays the clean corpus)."""
    case, _ = clean
    again = generate.build_case(3, generate.DEFAULT_SEED, Oracle(), load_bank(), tmp_path)
    generate.build_tier(again, "photo", tmp_path)
    assert generate.build_case(3, generate.DEFAULT_SEED, Oracle(), load_bank(), tmp_path) == case
