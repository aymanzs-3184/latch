"""P2 — painting: every span box is black on the right page; output is deterministic."""

from __future__ import annotations

import hashlib
import io

import pytest
from PIL import Image, PngImagePlugin

from latch import privacy
from latch.config import Settings
from latch.config.privacy import PrivacySettings
from latch.contracts import RedactionResult
from latch.privacy.paint import paint
from latch.privacy.redact import RuleBasedRedactor
from latch.privacy.tests.helpers import page_from_lines, white_png


def _result(*pages_lines: list[str]) -> RedactionResult:
    pages = [page_from_lines(lines, page=i + 1) for i, lines in enumerate(pages_lines)]
    return RuleBasedRedactor().redact(pages)


def _pixel(png: bytes, x: float, y: float) -> object:
    with Image.open(io.BytesIO(png)) as img:
        w, h = img.size
        return img.getpixel((min(int(x * w), w - 1), min(int(y * h), h - 1)))


class TestPaint:
    def test_every_span_box_is_black(self) -> None:
        result = _result(["Renter: Alex Example", "Phone: 0412 345 678"])
        (painted,) = paint([white_png(400, 400)], result)
        for span in result.spans:
            for box in span.boxes:
                cx, cy = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
                assert _pixel(painted, cx, cy) == (0, 0, 0), span.placeholder
                assert _pixel(painted, box.x0, box.y0) == (0, 0, 0)

    def test_text_outside_the_spans_is_untouched(self) -> None:
        result = _result(["Renter: Alex Example"])
        (painted,) = paint([white_png(400, 400)], result)
        label = page_from_lines(["Renter: Alex Example"]).words[0]
        assert _pixel(painted, (label.x0 + label.x1) / 2, (label.y0 + label.y1) / 2) == (
            255,
            255,
            255,
        )

    def test_spans_land_on_their_own_page(self) -> None:
        result = _result(["Rent: $500.00 per week"], ["Witness: Jo Citizen"])
        first, second = paint([white_png(400, 400), white_png(400, 400)], result)
        with Image.open(io.BytesIO(first)) as img:
            assert img.getextrema() == ((255, 255), (255, 255), (255, 255))  # nothing painted
        (span,) = result.spans
        box = span.boxes[0]
        assert _pixel(second, (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2) == (0, 0, 0)

    def test_same_input_same_bytes(self) -> None:
        result = _result(["Renter: Alex Example"])
        a = paint([white_png()], result)
        b = paint([white_png()], result)
        assert hashlib.sha256(a[0]).digest() == hashlib.sha256(b[0]).digest()

    def test_metadata_from_the_upload_is_dropped(self) -> None:
        """A phone camera's PNG can carry text chunks (device, location, a filename with a
        name in it). The painted image must not."""
        info = PngImagePlugin.PngInfo()
        info.add_text("Author", "Alex Example")
        buf = io.BytesIO()
        Image.new("RGB", (50, 50), (255, 255, 255)).save(buf, format="PNG", pnginfo=info)
        (painted,) = paint([buf.getvalue()], _result(["nothing to redact"]))
        assert b"Alex Example" not in painted
        with Image.open(io.BytesIO(painted)) as img:
            assert "Author" not in img.info

    @pytest.mark.parametrize("mode", ["L", "RGBA"])
    def test_greyscale_and_alpha_pages(self, mode: str) -> None:
        result = _result(["Renter: Alex Example"])
        (painted,) = paint([white_png(400, 400, mode)], result)
        box = result.spans[0].boxes[0]
        black = 0 if mode == "L" else (0, 0, 0, 255)
        assert _pixel(painted, (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2) == black

    def test_image_count_must_match_page_count(self) -> None:
        with pytest.raises(ValueError, match="2 images for 1 pages"):
            paint([white_png(), white_png()], _result(["x"]))

    def test_the_built_redactor_paints(self) -> None:
        redactor = privacy.build_redactor(Settings())
        result = redactor.redact([page_from_lines(["Renter: Alex Example"])])
        (painted,) = redactor.paint([white_png(400, 400)], result)
        box = result.spans[0].boxes[0]
        assert _pixel(painted, (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2) == (0, 0, 0)


def test_ner_without_a_backend_fails_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys  # noqa: PLC0415

    from latch.privacy.ner import PresidioPersonDetector  # noqa: PLC0415

    monkeypatch.setattr(PresidioPersonDetector, "_engine", None)
    monkeypatch.setitem(sys.modules, "presidio_analyzer", None)  # import now fails
    with pytest.raises(RuntimeError, match="NER backend cannot load"):
        privacy.build_redactor(Settings(privacy=PrivacySettings(ner_enabled=True)))
