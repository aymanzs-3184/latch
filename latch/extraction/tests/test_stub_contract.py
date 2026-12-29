"""Integration guarantee: whatever the factories return satisfies the port and produces
contract-valid output. Keep this passing when the real implementation lands."""

from uuid import uuid4

from latch import extraction
from latch.config import Settings
from latch.contracts import FIXTURES_DIR, Clause, DocumentRef, FieldName, LeaseExtraction
from latch.contracts.ports import Extractor, Segmenter, TextLayerReader

DOC = DocumentRef(
    document_id=uuid4(), case_id=uuid4(), raw_key="raw/x/y", content_type="application/pdf"
)


async def test_text_layer():
    reader = extraction.build_text_layer(Settings())
    assert isinstance(reader, TextLayerReader)
    rendered = await reader.read(DOC, (FIXTURES_DIR / "lease_sample.pdf").read_bytes())
    assert len(rendered.pages) == len(rendered.page_images_png) >= 1
    assert all(img.startswith(b"\x89PNG") for img in rendered.page_images_png)


async def test_extractor():
    ex = extraction.build_extractor(Settings())
    assert isinstance(ex, Extractor)
    rendered = await extraction.build_text_layer(Settings()).read(DOC, b"")
    x = await ex.extract(DOC, rendered.page_images_png, rendered.pages)
    LeaseExtraction.model_validate(x.model_dump())
    assert x.document_id == DOC.document_id
    assert set(x.fields) == set(FieldName)


def test_segmenter():
    seg = extraction.build_segmenter(Settings())
    assert isinstance(seg, Segmenter)
    clauses = seg.segment(DOC, [])
    assert clauses
    for c in clauses:
        Clause.model_validate(c.model_dump())
        assert c.document_id == DOC.document_id
    assert [c.ordinal for c in clauses] == sorted(c.ordinal for c in clauses)
