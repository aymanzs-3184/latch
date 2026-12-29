"""Word (.docx) bytes → PDF bytes, so a Word lease takes the normal PDF path.

A Gotenberg container does the layout (LibreOffice behind an HTTP API; `gotenberg` in
docker-compose). Every later stage then sees a real PDF with a real text layer, so page
images, word boxes and redaction need no Word-specific code.

The untrusted .docx is opened inside that container, not in the worker, which holds the
database and object-store credentials.

We ask for PDF/UA output, which makes LibreOffice tag the PDF: every Word paragraph
becomes a structure element. text_layer reads those tags, so the segmenter still knows
where the Word paragraphs were without the worker ever parsing the .docx itself.
"""

import logging

import httpx

from .errors import ConverterUnavailable, UnreadableDocument

log = logging.getLogger(__name__)

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_ZIP_MAGIC = b"PK\x03\x04"  # a .docx is a zip archive
_CONVERT_PATH = "/forms/libreoffice/convert"
_SERVER_DOWN = {502, 503, 504}  # Gotenberg or its proxy is down, not a bad file


def docx_to_pdf(
    data: bytes,
    *,
    url: str,
    timeout_s: float = 60.0,
    transport: httpx.BaseTransport | None = None,
) -> bytes:
    """Convert .docx bytes to PDF bytes with the Gotenberg server at `url`.

    `transport` is for tests only. Raises UnreadableDocument("corrupt_docx") for a file
    that isn't a Word document or that LibreOffice can't convert, and ConverterUnavailable
    when the server can't be reached.
    """
    if not data.startswith(_ZIP_MAGIC):
        raise UnreadableDocument("corrupt_docx")

    files = {"files": ("lease.docx", data, DOCX)}
    form = {"pdfua": "true"}  # tagged PDF: keeps the Word paragraph boundaries
    try:
        with httpx.Client(timeout=timeout_s, transport=transport) as client:
            resp = client.post(url.rstrip("/") + _CONVERT_PATH, files=files, data=form)
    except httpx.TimeoutException as e:
        log.warning("docx_convert_timeout", extra={"timeout_s": timeout_s})
        raise UnreadableDocument("corrupt_docx") from e
    except httpx.TransportError as e:  # connection refused, DNS, ...
        log.warning("docx_converter_unreachable")
        raise ConverterUnavailable from e

    if resp.status_code in _SERVER_DOWN:
        log.warning("docx_converter_unreachable", extra={"status": resp.status_code})
        raise ConverterUnavailable
    if resp.status_code != httpx.codes.OK or not resp.content.startswith(b"%PDF"):
        log.info("docx_convert_failed", extra={"status": resp.status_code})
        raise UnreadableDocument("corrupt_docx")
    return resp.content
