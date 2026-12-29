"""Regenerate the synthetic test documents in this folder. All made up; no real lease or person.

    python -m latch.extraction.tests.fixtures.make_fixtures

| file                     | what it exercises                                                |
|--------------------------|------------------------------------------------------------------|
| lease_weekly_3page.pdf   | text PDF: 3 pages, header/footer on each, additional terms       |
| lease_weekly_scan.pdf    | the same lease as an image-only PDF (grey, tilted, noisy) → OCR  |
| lease_weekly_photo.jpg   | page 1 photographed: perspective, shadow, background → dewarp    |
| not_a_lease.pdf          | an electricity bill → the model should say NotALease             |
| expected.json            | the true values for each file                                    |

Seeded, so the same code gives the same images. Commit the outputs alongside this script.
"""

import io
import json
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from latch.extraction.render import render
from latch.extraction.tests.pdfgen import Page, build_pdf

HERE = Path(__file__).parent
SEED = 203

HEADER = "Residential Rental Agreement - Form 1 (SYNTHETIC TEST DOCUMENT)"


def _footer(n: int) -> str:
    return f"Page {n} of 3"


LEASE_PAGES = [
    Page(
        lines=[
            HEADER,
            "Residential Tenancies Act 1997 (Vic) section 26(1)",
            "",
            "1. Date of agreement: 1/7/2025",
            "2. Rental provider: Pat Example, 22 Sample Avenue, Brunswick VIC 3056",
            "3. Renter: Sam Student",
            "4. Premises: Apartment 7, 5 Imaginary Lane, Clayton VIC 3168",
            "5. Fixed term agreement. Start date: 15/7/2025 End date: 14/7/2026",
            "6. Rent: $620.00 per week, payable every week in advance",
            "   by bank transfer to the account the rental provider nominates.",
            "7. Bond: $3,000.00 to be lodged with the RTBA within 10 business days",
            "8. Urgent repairs: contact the agent on 03 9000 1111",
            "",
            _footer(1),
        ]
    ),
    Page(
        lines=[
            HEADER,
            "",
            "9. The renter must keep the premises reasonably clean and must",
            "   notify the rental provider of any damage as soon as practicable.",
            "10. The rental provider must ensure the premises are vacant and",
            "    reasonably clean when the renter moves in.",
            "11. Smoke alarms are tested every 12 months by the rental provider.",
            "",
            _footer(2),
        ]
    ),
    Page(
        lines=[
            HEADER,
            "",
            "Additional terms",
            "A1. The renter must pay for professional carpet steam cleaning",
            "    at the end of the tenancy, whatever the condition of the carpet.",
            "A2. The renter must not keep any pets at the premises.",
            "A3. Rent will increase by $40.00 per week after six months.",
            "",
            _footer(3),
        ]
    ),
]

EXPECTED_LEASE = {
    "rent_amount": "620.00",
    "rent_period": "week",
    "bond_amount": "3000.00",
    "agreement_date": "2025-07-01",
    "start_date": "2025-07-15",
    "end_date": "2026-07-14",
}

BILL = [
    Page(
        lines=[
            "SPARKY POWER CO. - TAX INVOICE (SYNTHETIC TEST DOCUMENT)",
            "",
            "Account: 0000 1234 5678    Issued: 3/9/2025",
            "Supply address: Apartment 7, 5 Imaginary Lane, Clayton VIC 3168",
            "",
            "Usage 1/6/2025 - 31/8/2025: 412 kWh at $0.31     $127.72",
            "Daily supply charge 92 days at $1.10             $101.20",
            "Total due by 24/9/2025                           $228.92",
            "",
            "Pay by BPAY: biller code 0000, reference 1234 5678",
        ]
    )
]


def _decode(png: bytes, flags: int) -> np.ndarray:
    img = cv2.imdecode(np.frombuffer(png, np.uint8), flags)
    if img is None:
        raise ValueError("not an image")
    return img


def _scan(png: bytes, rng: np.random.Generator) -> Image.Image:
    """Photocopier look: grey, a slight tilt, speckle, low contrast."""
    img = _decode(png, cv2.IMREAD_GRAYSCALE)
    h, w = img.shape
    angle = float(rng.uniform(-1.5, 1.5))
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    img = cv2.warpAffine(img, m, (w, h), borderValue=245)
    noise = rng.normal(0, 6, img.shape)
    img = np.clip(img.astype(np.float64) * 0.85 + 30 + noise, 0, 255).astype(np.uint8)
    img = cv2.GaussianBlur(img, (0, 0), 0.6)  # toner spread; also keeps the JPEG small
    return Image.fromarray(img)


def _photo(png: bytes, rng: np.random.Generator) -> Image.Image:
    """Phone photo look: page on a desk, perspective, a shadow gradient, slight blur."""
    page = _decode(png, cv2.IMREAD_COLOR)
    h, w = page.shape[:2]
    out_w, out_h = int(w * 1.25), int(h * 1.2)
    desk = np.full((out_h, out_w, 3), (92, 110, 128), np.uint8)  # brownish table (BGR)
    desk = np.clip(desk + rng.normal(0, 8, desk.shape), 0, 255).astype(np.uint8)

    def jitter() -> float:
        return float(rng.uniform(-0.04, 0.04))

    src = np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float32)
    dst = np.array(
        [
            [out_w * (0.10 + jitter()), out_h * (0.06 + jitter())],
            [out_w * (0.90 + jitter()), out_h * (0.09 + jitter())],
            [out_w * (0.93 + jitter()), out_h * (0.95 + jitter())],
            [out_w * (0.07 + jitter()), out_h * (0.92 + jitter())],
        ],
        dtype=np.float32,
    )
    warped = cv2.warpPerspective(page, cv2.getPerspectiveTransform(src, dst), (out_w, out_h))
    mask = cv2.warpPerspective(
        np.full((h, w), 255, np.uint8), cv2.getPerspectiveTransform(src, dst), (out_w, out_h)
    )
    img = np.where(mask[..., None] > 0, warped, desk)

    shade = np.linspace(1.0, 0.7, out_w)[None, :, None]  # light from the left
    img = np.clip(img * shade, 0, 255).astype(np.uint8)
    img = cv2.GaussianBlur(img, (0, 0), 0.8)
    return Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))


def _image_pdf(images: list[Image.Image]) -> bytes:
    """Image-only PDF, one JPEG per page. Fixed dates, so the bytes are reproducible."""
    jpegs = []
    for img in images:
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=70)
        jpegs.append(Image.open(io.BytesIO(buf.getvalue())))
    fixed = time.strptime("2025-01-01", "%Y-%m-%d")  # Pillow wants a struct_time
    out = io.BytesIO()
    jpegs[0].save(
        out,
        format="PDF",
        save_all=True,
        append_images=jpegs[1:],
        resolution=150,
        creationDate=fixed,
        modDate=fixed,
    )
    return out.getvalue()


def main() -> None:
    rng = np.random.default_rng(SEED)
    lease_pdf = build_pdf(LEASE_PAGES)
    (HERE / "lease_weekly_3page.pdf").write_bytes(lease_pdf)
    (HERE / "not_a_lease.pdf").write_bytes(build_pdf(BILL))

    pages_png = render(lease_pdf, "application/pdf", dpi=150).images_png
    scans = [_scan(png, rng) for png in pages_png]
    (HERE / "lease_weekly_scan.pdf").write_bytes(_image_pdf(scans))

    buf = io.BytesIO()
    _photo(pages_png[0], rng).save(buf, format="JPEG", quality=80)
    (HERE / "lease_weekly_photo.jpg").write_bytes(buf.getvalue())

    expected = {
        "lease_weekly_3page.pdf": {"is_lease": True, "fields": EXPECTED_LEASE, "pages": 3},
        "lease_weekly_scan.pdf": {"is_lease": True, "fields": EXPECTED_LEASE, "pages": 3},
        # a photo of page 1 only: everything the six fields need is on it
        "lease_weekly_photo.jpg": {"is_lease": True, "fields": EXPECTED_LEASE, "pages": 1},
        "not_a_lease.pdf": {"is_lease": False, "fields": None, "pages": 1},
        "_note": (
            "Weekly rent 620.00 -> bond cap is one month's rent (2686.67), so the 3000.00 bond "
            "is a vic.bond.maximum breach. A1 (cleaning) and A3 (increase) are review clauses."
        ),
    }
    (HERE / "expected.json").write_text(json.dumps(expected, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
