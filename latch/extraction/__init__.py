"""Extraction: text layer / OCR, VLM field extraction, clause segmentation.

Factories are frozen (name + signature). Replace what they return, never rename them.
"""

from latch.config import Settings
from latch.config.extraction import ExtractionSettings
from latch.contracts.ports import Extractor, Segmenter, TextLayerReader

from ._stub import StubExtractor, StubSegmenter, StubTextLayerReader
from .extractor import VlmExtractor
from .segment import FormSegmenter
from .text_layer import TextLayer
from .vlm import ClaudeCliClient, OpenAIClient, RecordingClient, ReplayClient, VLMClient


def build_text_layer(s: Settings) -> TextLayerReader:
    """Real reader whenever extraction runs for real; the stub only in stub mode."""
    if s.extraction.mode == "stub":
        return StubTextLayerReader()
    return TextLayer(s.extraction)


def build_extractor(s: Settings) -> Extractor:
    x = s.extraction
    match x.mode:
        case "stub":
            return StubExtractor()
        case "live":
            return VlmExtractor(_live_client(x), x)
        case "record":
            return VlmExtractor(
                RecordingClient(_live_client(x), x.cassette_dir, x.prompt_version), x
            )
        case "replay":
            return VlmExtractor(ReplayClient(x.cassette_dir, x.model_id, x.prompt_version), x)


def _live_client(x: ExtractionSettings) -> VLMClient:
    if x.provider == "openai":
        return OpenAIClient(x)
    if x.provider == "claude-cli":
        return ClaudeCliClient(x)
    raise NotImplementedError(f"no client for provider {x.provider!r} yet")


def build_segmenter(s: Settings) -> Segmenter:
    """Real Form 1 segmenter whenever extraction runs for real; the stub only in stub mode."""
    if s.extraction.mode == "stub":
        return StubSegmenter()
    return FormSegmenter()


__all__ = ["build_extractor", "build_segmenter", "build_text_layer"]
