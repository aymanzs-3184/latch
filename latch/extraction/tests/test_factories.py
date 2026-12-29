"""The real classes behind the frozen factories satisfy the ports (E9)."""

from uuid import uuid4

import pytest
from pydantic import SecretStr

from latch import extraction
from latch.config import Settings
from latch.config.extraction import ExtractionSettings
from latch.contracts import FIXTURES_DIR, DocumentRef
from latch.contracts.ports import Extractor, TextLayerReader
from latch.extraction.extractor import VlmExtractor
from latch.extraction.text_layer import TextLayer
from latch.extraction.vlm import OpenAIClient, RecordingClient, ReplayClient


def _settings(**kw) -> Settings:
    return Settings(extraction=ExtractionSettings(**kw))


LIVE = {"model_id": "gpt-test-2025-01-01", "api_key": SecretStr("sk-x")}


async def test_real_text_layer_outside_stub_mode():
    reader = extraction.build_text_layer(_settings(mode="replay"))
    assert isinstance(reader, TextLayer) and isinstance(reader, TextLayerReader)
    assert not getattr(reader, "IS_STUB", False)
    doc = DocumentRef(
        document_id=uuid4(), case_id=uuid4(), raw_key="raw/x", content_type="application/pdf"
    )
    r = await reader.read(doc, (FIXTURES_DIR / "lease_sample.pdf").read_bytes())
    assert len(r.pages) == len(r.page_images_png) >= 1
    assert all(img.startswith(b"\x89PNG") for img in r.page_images_png)


@pytest.mark.parametrize(
    ("mode", "client_type"),
    [("live", OpenAIClient), ("record", RecordingClient), ("replay", ReplayClient)],
)
def test_extractor_modes(mode, client_type):
    ex = extraction.build_extractor(_settings(mode=mode, **LIVE))
    assert isinstance(ex, VlmExtractor) and isinstance(ex, Extractor)
    assert isinstance(ex.client, client_type)
    assert ex.model_id == "gpt-test-2025-01-01"


def test_live_mode_without_credentials_fails_at_startup():
    with pytest.raises(ValueError, match="API_KEY"):
        extraction.build_extractor(_settings(mode="live"))


def test_unimplemented_provider():
    with pytest.raises(NotImplementedError):
        extraction.build_extractor(_settings(mode="live", provider="anthropic", **LIVE))
