import hashlib
import io

import pytest
from PIL import Image, ImageDraw

from latch.contracts import FIXTURES_DIR
from latch.extraction.errors import UnreadableDocument
from latch.extraction.render import dewarp_page, render
from latch.extraction.tests.pdfgen import LEASE_LINES, Page, build_pdf

SAMPLE = (FIXTURES_DIR / "lease_sample.pdf").read_bytes()


def _img(png: bytes) -> Image.Image:
    return Image.open(io.BytesIO(png))


def _jpeg(img: Image.Image, **kw) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", **kw)
    return buf.getvalue()


def test_pdf_render_is_deterministic():
    a, b = render(SAMPLE, "application/pdf"), render(SAMPLE, "application/pdf")
    assert [hashlib.sha256(p).hexdigest() for p in a.images_png] == [
        hashlib.sha256(p).hexdigest() for p in b.images_png
    ]


def test_pdf_pages_at_dpi():
    r = render(build_pdf([Page(LEASE_LINES), Page()]), "application/pdf", dpi=72)
    assert len(r.images_png) == 2
    assert r.sizes[0] == (595, 842)
    assert _img(r.images_png[0]).mode == "RGB"


def test_too_many_pages():
    with pytest.raises(UnreadableDocument) as e:
        render(build_pdf([Page()] * 3), "application/pdf", max_pages=2)
    assert e.value.code == "too_many_pages"


@pytest.mark.parametrize(
    ("data", "ctype", "code"),
    [
        (b"not a pdf", "application/pdf", "corrupt_pdf"),
        (b"not an image", "image/jpeg", "corrupt_image"),
        (b"", "text/plain", "unsupported_type"),
    ],
)
def test_unreadable(data, ctype, code):
    with pytest.raises(UnreadableDocument) as e:
        render(data, ctype)
    assert e.value.code == code


def test_exif_rotation_applied():
    exif = Image.Exif()
    exif[0x0112] = 6  # "rotate 90 CW to display": stored landscape, shown portrait
    data = _jpeg(Image.new("RGB", (400, 200), "white"), exif=exif.tobytes())
    r = render(data, "image/jpeg")
    assert r.sizes[0] == (200, 400)


def test_photo_resized_to_max_side():
    data = _jpeg(Image.new("RGB", (3000, 1500), "white"))
    r = render(data, "image/jpeg", max_side=1000)
    assert max(r.sizes[0]) == 1000


def test_heic_supported():
    pillow_heif = pytest.importorskip("pillow_heif")
    buf = io.BytesIO()
    try:
        Image.new("RGB", (64, 32), "white").save(buf, format="HEIF")
    except (OSError, KeyError, ValueError):
        pytest.skip("libheif built without an encoder")
    assert pillow_heif
    assert render(buf.getvalue(), "image/heic").sizes[0] == (64, 32)


def test_dewarp_noop_on_clean_scan():
    img = Image.new("RGB", (400, 600), "white")
    ImageDraw.Draw(img).text((20, 20), "Rent: $620.00 per week", fill="black")
    assert dewarp_page(img) is img


def test_dewarp_flattens_photographed_page():
    img = Image.new("RGB", (800, 800), (40, 40, 40))  # dark table
    ImageDraw.Draw(img).polygon([(150, 100), (650, 140), (620, 700), (120, 660)], fill="white")
    out = dewarp_page(img)
    assert out is not img
    w, h = out.size
    assert 450 < w < 560 and 500 < h < 620  # roughly the page's own size
    assert out.getpixel((w // 2, h // 2)) == (255, 255, 255)
