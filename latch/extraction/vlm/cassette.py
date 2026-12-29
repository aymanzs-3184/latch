"""Fixture record/replay so CI and `make eval` never touch the network.

Keyed by the ORIGINAL upload's sha256 (not the rendered images): the model returns
as-printed strings, which don't depend on our rendering, so a rendering or redaction
change doesn't invalidate every cassette.
File: `<cassette_dir>/<key[:2]>/<key>.json` = {"model_id", "prompt_version", "response"}.
"""

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..errors import CassetteMissing
from .base import VLMClient


def cassette_key(
    model_id: str, prompt_version: str, document_sha256: str, temperature: float, sample_index: int
) -> str:
    parts = (model_id, prompt_version, document_sha256, f"{temperature:.2f}", str(sample_index))
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()


def cassette_path(cassette_dir: Path, key: str) -> Path:
    return cassette_dir / key[:2] / f"{key}.json"


def _require_sha(document_sha256: str) -> None:
    # Without the hash every document would share one cassette. Refuse loudly.
    if not document_sha256:
        raise ValueError("cassette clients need DocumentRef.sha256")


class ReplayClient:
    """Implements VLMClient from recorded files only. Missing → CassetteMissing, never network."""

    def __init__(self, cassette_dir: Path, model_id: str, prompt_version: str) -> None:
        self.cassette_dir = cassette_dir
        self.model_id = model_id
        self.prompt_version = prompt_version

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
        _require_sha(document_sha256)
        key = cassette_key(
            self.model_id, self.prompt_version, document_sha256, temperature, sample_index
        )
        path = cassette_path(self.cassette_dir, key)
        if not path.is_file():
            raise CassetteMissing(key)
        response: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))["response"]
        return response


class RecordingClient:
    """Implements VLMClient: calls the live client and writes the cassette."""

    def __init__(self, inner: VLMClient, cassette_dir: Path, prompt_version: str) -> None:
        self.inner = inner
        self.cassette_dir = cassette_dir
        self.model_id = inner.model_id
        self.prompt_version = prompt_version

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
        _require_sha(document_sha256)
        response = await self.inner.complete_json(
            images_png=images_png,
            page_texts=page_texts,
            prompt=prompt,
            schema=schema,
            temperature=temperature,
            sample_index=sample_index,
            document_sha256=document_sha256,
        )
        key = cassette_key(
            self.model_id, self.prompt_version, document_sha256, temperature, sample_index
        )
        path = cassette_path(self.cassette_dir, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {"model_id": self.model_id, "prompt_version": self.prompt_version,
                  "response": response}  # fmt: skip
        path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return response
