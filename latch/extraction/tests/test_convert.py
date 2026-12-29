"""Word (.docx) uploads: conversion to PDF via Gotenberg, and the text layer reading it.

Gotenberg isn't running in CI, so most tests use an `httpx.MockTransport`; the last one
(`-m network`) converts a real file against `make dev-up`'s container.
"""

import io
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx
import pytest

from latch.config.extraction import ExtractionSettings
from latch.contracts import DocumentRef
from latch.extraction import text_layer
from latch.extraction.convert import DOCX, docx_to_pdf
from latch.extraction.errors import ConverterUnavailable, UnreadableDocument
from latch.extraction.segment import FormSegmenter
from latch.extraction.tests.pdfgen import LEASE_LINES, Page, build_pdf
from latch.extraction.text_layer import TextLayer

URL = "http://gotenberg.test"
FAKE_DOCX = b"PK\x03\x04 not really a word file"
LEASE_PDF = build_pdf([Page(LEASE_LINES)])


def _doc() -> DocumentRef:
    return DocumentRef(document_id=uuid4(), case_id=uuid4(), raw_key="raw/x", content_type=DOCX)


def _server(
    respond: Callable[[httpx.Request], httpx.Response],
) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    """A fake Gotenberg that records the requests it gets."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return respond(request)

    return httpx.MockTransport(handler), seen


def test_converts_to_pdf() -> None:
    transport, seen = _server(lambda r: httpx.Response(200, content=LEASE_PDF))
    assert docx_to_pdf(FAKE_DOCX, url=URL + "/", transport=transport) == LEASE_PDF
    (req,) = seen
    assert req.method == "POST"
    assert str(req.url) == URL + "/forms/libreoffice/convert"
    body = req.read()
    assert b'name="files"; filename="lease.docx"' in body
    assert FAKE_DOCX in body
    # A tagged PDF, so text_layer can see where the Word paragraphs were
    assert b'name="pdfua"\r\n\r\ntrue' in body


def test_not_a_zip_is_rejected_before_converting() -> None:
    transport, seen = _server(lambda r: httpx.Response(200, content=LEASE_PDF))
    with pytest.raises(UnreadableDocument) as e:
        docx_to_pdf(b"%PDF-1.7 pretending to be word", url=URL, transport=transport)
    assert e.value.code == "corrupt_docx"
    assert seen == []


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(400, text="LibreOffice failed to convert"),
        httpx.Response(500),
        httpx.Response(200, content=b"not a pdf"),
    ],
)
def test_failed_conversion_is_corrupt(response: httpx.Response) -> None:
    transport, _ = _server(lambda r: response)
    with pytest.raises(UnreadableDocument) as e:
        docx_to_pdf(FAKE_DOCX, url=URL, transport=transport)
    assert e.value.code == "corrupt_docx"


def test_timeout_is_corrupt() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    transport, _ = _server(respond)
    with pytest.raises(UnreadableDocument) as e:
        docx_to_pdf(FAKE_DOCX, url=URL, transport=transport)
    assert e.value.code == "corrupt_docx"


def test_unreachable_server_is_not_the_students_fault() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    transport, _ = _server(respond)
    with pytest.raises(ConverterUnavailable):
        docx_to_pdf(FAKE_DOCX, url=URL, transport=transport)


@pytest.mark.parametrize("status", [502, 503, 504])
def test_server_down_status_is_unavailable(status: int) -> None:
    transport, _ = _server(lambda r: httpx.Response(status))
    with pytest.raises(ConverterUnavailable):
        docx_to_pdf(FAKE_DOCX, url=URL, transport=transport)


async def test_text_layer_reads_docx_as_pdf(monkeypatch: pytest.MonkeyPatch) -> None:
    transport, seen = _server(lambda r: httpx.Response(200, content=LEASE_PDF))

    def fake(data: bytes, **kwargs: Any) -> bytes:
        return docx_to_pdf(data, **kwargs, transport=transport)

    monkeypatch.setattr(text_layer, "docx_to_pdf", fake)
    s = ExtractionSettings(render_dpi=72, docx_converter_url=URL)
    r = await TextLayer(s).read(_doc(), FAKE_DOCX)
    assert str(seen[0].url).startswith(URL)
    assert len(r.pages) == len(r.page_images_png) == 1
    assert r.pages[0].source == "pdf_text_layer"
    assert r.pages[0].text.splitlines() == LEASE_LINES


@pytest.mark.network
@pytest.mark.enable_socket
async def test_real_gotenberg_round_trip() -> None:
    """Needs `make dev-up` (Gotenberg on localhost:3100)."""
    s = ExtractionSettings(render_dpi=72)
    try:
        httpx.get(s.docx_converter_url + "/health", timeout=2)
    except httpx.TransportError:
        pytest.skip("Gotenberg not running")
    docx = pytest.importorskip("docx")
    d = docx.Document()
    for line in LEASE_LINES:
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)

    r = await TextLayer(s).read(_doc(), buf.getvalue())
    assert r.pages[0].source == "pdf_text_layer"
    text = " ".join(p.text for p in r.pages)
    assert all(line.split()[0] in text for line in LEASE_LINES)


@pytest.mark.network
@pytest.mark.enable_socket
async def test_real_gotenberg_keeps_word_paragraphs() -> None:
    """Needs `make dev-up`. Single-spaced Word paragraphs come back as one clause each,
    and a Word-numbered list item keeps its number with its text."""
    s = ExtractionSettings(render_dpi=72)
    try:
        httpx.get(s.docx_converter_url + "/health", timeout=2)
    except httpx.TransportError:
        pytest.skip("Gotenberg not running")
    docx = pytest.importorskip("docx")
    d = docx.Document()
    d.styles["Normal"].paragraph_format.space_after = 0
    d.add_paragraph("Rent: $600 per week, six weeks payable upfront")
    d.add_paragraph("Bond: $3,100")
    d.add_paragraph("Additional Terms: The tenant must hold contents insurance.")
    d.add_paragraph("The landlord may enter at any time without notice.", style="List Number")
    buf = io.BytesIO()
    d.save(buf)

    r = await TextLayer(s).read(_doc(), buf.getvalue())
    words = {w.text: w for w in r.pages[0].words}
    assert words["Rent:"].paragraph is not None
    assert words["Rent:"].paragraph != words["Bond:"].paragraph
    assert words["1."].paragraph == words["notice."].paragraph

    clauses = FormSegmenter().segment(_doc(), r.pages)
    assert [c.text for c in clauses] == [
        "Rent: $600 per week, six weeks payable upfront",
        "Bond: $3,100",
        "The tenant must hold contents insurance.",
        "The landlord may enter at any time without notice.",
    ]
