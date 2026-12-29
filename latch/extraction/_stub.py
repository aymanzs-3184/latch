"""Phase 0 stubs for the extraction ports. Replace the internals, keep the factory names."""

import struct
import zlib
from collections.abc import Sequence
from typing import ClassVar

from pydantic import TypeAdapter

from latch.contracts import (
    FIXTURES_DIR,
    Clause,
    DocumentRef,
    LeaseExtraction,
    PageText,
    RenderedDocument,
)


def blank_png(width: int = 8, height: int = 8) -> bytes:
    """A valid white greyscale PNG (no imaging dependency needed)."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    raw = b"".join(b"\x00" + b"\xff" * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


class StubTextLayerReader:
    """One page, text from fixtures/pages.json, a blank page image."""

    IS_STUB: ClassVar[bool] = True

    def __init__(self) -> None:
        raw = (FIXTURES_DIR / "pages.json").read_text(encoding="utf-8")
        self._pages = tuple(TypeAdapter(list[PageText]).validate_json(raw))

    async def read(self, doc: DocumentRef, data: bytes) -> RenderedDocument:
        return RenderedDocument(
            pages=self._pages, page_images_png=tuple(blank_png() for _ in self._pages)
        )


class StubExtractor:
    """Returns fixtures/extraction_ok.json with document_id swapped."""

    IS_STUB: ClassVar[bool] = True
    model_id: str = "stub-vlm@fixture"
    prompt_version: str = "extract_v1"

    def __init__(self, fixture: str = "extraction_ok.json") -> None:
        raw = (FIXTURES_DIR / fixture).read_text(encoding="utf-8")
        self._x = LeaseExtraction.model_validate_json(raw)

    async def extract(
        self, doc: DocumentRef, page_images_png: Sequence[bytes], pages: Sequence[PageText]
    ) -> LeaseExtraction:
        return self._x.model_copy(update={"document_id": doc.document_id})


class StubSegmenter:
    """Returns fixtures/clauses.json with document_id swapped."""

    IS_STUB: ClassVar[bool] = True

    def __init__(self) -> None:
        raw = (FIXTURES_DIR / "clauses.json").read_text(encoding="utf-8")
        self._clauses = TypeAdapter(list[Clause]).validate_json(raw)

    def segment(self, doc: DocumentRef, pages: Sequence[PageText]) -> list[Clause]:
        return [c.model_copy(update={"document_id": doc.document_id}) for c in self._clauses]
