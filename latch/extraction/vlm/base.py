"""The provider-neutral model client port. Only `latch.extraction` uses it."""

from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class VLMClient(Protocol):
    model_id: str

    async def complete_json(
        self,
        *,
        images_png: Sequence[bytes],
        page_texts: Sequence[str | None],
        prompt: str,
        schema: dict[str, Any],
        temperature: float,
        sample_index: int,
        document_sha256: str,
    ) -> dict[str, Any]:
        """One sample. `page_texts[i]` is page i+1's PDF text layer, or None for an
        image-only page (photo / scan). Returns the parsed JSON object, or {} when the
        provider refused, truncated, or returned non-JSON (the extractor counts {} as an
        invalid sample). `document_sha256` is the original upload's hash, used only by
        cassette clients."""
        ...


def page_text_block(page_no: int, text: str) -> str:
    """How a page's text layer is shown to the model (the prompt refers to these tags)."""
    return f'<page_text page="{page_no}">\n{text}\n</page_text>'
