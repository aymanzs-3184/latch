"""Live OpenAI client: Chat Completions with image inputs + strict Structured Outputs.

Plain httpx (already a core dependency), no SDK. Logs model id, latency, token counts and
retry count only — never prompt, page text, images or response content.
"""

import base64
import json
import logging
import time
from collections.abc import Sequence
from typing import Any

import httpx
from tenacity import (
    AsyncRetrying,
    RetryError,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)
from tenacity.wait import wait_base

from latch.config.extraction import ExtractionSettings

from ..errors import VlmUnavailable
from ..schema import SCHEMA_NAME
from .base import page_text_block

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 4
_RETRY_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504})


def _retryable(e: BaseException) -> bool:
    if isinstance(e, httpx.HTTPStatusError):
        return e.response.status_code in _RETRY_STATUS
    return isinstance(e, httpx.TransportError)  # timeouts, connection resets


class OpenAIClient:
    """Implements VLMClient."""

    def __init__(
        self, s: ExtractionSettings, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        if not s.model_id or s.api_key is None or not s.api_key.get_secret_value():
            raise ValueError(
                "LATCH_EXTRACTION__MODEL_ID and LATCH_EXTRACTION__API_KEY must be set "
                f"for extraction mode {s.mode!r}"
            )
        self.model_id = s.model_id
        self._s = s
        self._http = httpx.AsyncClient(
            base_url=s.base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {s.api_key.get_secret_value()}"},
            timeout=s.timeout_s,
            transport=transport,
        )
        self._wait: wait_base = wait_exponential(multiplier=1, min=1, max=20)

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
        body = {
            "model": self.model_id,
            "temperature": temperature,
            "max_completion_tokens": self._s.max_output_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": SCHEMA_NAME, "strict": True, "schema": schema},
            },
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": _user_content(images_png, page_texts)},
            ],
        }
        started = time.monotonic()
        attempts = 0
        try:
            async for attempt in AsyncRetrying(
                stop=stop_after_attempt(MAX_ATTEMPTS),
                wait=self._wait,
                retry=retry_if_exception(_retryable),
            ):
                with attempt:
                    attempts += 1
                    resp = await self._http.post("/chat/completions", json=body)
                    resp.raise_for_status()
        except RetryError as e:
            log.warning("vlm_unavailable", extra={"model_id": self.model_id, "attempts": attempts})
            raise VlmUnavailable(f"{self.model_id}: gave up after {attempts} attempts") from e
        data = resp.json()
        usage = data.get("usage") or {}
        log.info(
            "vlm_call",
            extra={
                "model_id": self.model_id,
                "sample_index": sample_index,
                "latency_ms": round((time.monotonic() - started) * 1000),
                "input_tokens": usage.get("prompt_tokens"),
                "output_tokens": usage.get("completion_tokens"),
                "retries": attempts - 1,
            },
        )
        return _parse_choice(data)

    async def aclose(self) -> None:
        await self._http.aclose()


def _user_content(
    images_png: Sequence[bytes], page_texts: Sequence[str | None]
) -> list[dict[str, Any]]:
    parts: list[dict[str, Any]] = []
    for i, png in enumerate(images_png):
        page_no = i + 1
        parts.append({"type": "text", "text": f"Page {page_no}:"})
        url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
        parts.append({"type": "image_url", "image_url": {"url": url, "detail": "high"}})
        text = page_texts[i] if i < len(page_texts) else None
        if text:
            parts.append({"type": "text", "text": page_text_block(page_no, text)})
    return parts


def _parse_choice(data: dict[str, Any]) -> dict[str, Any]:
    """The structured object, or {} on refusal / truncation / malformed JSON."""
    try:
        choice = data["choices"][0]
        msg = choice["message"]
    except (KeyError, IndexError, TypeError):
        return {}
    if msg.get("refusal") or choice.get("finish_reason") != "stop":
        log.warning("vlm_unusable_response", extra={"finish_reason": choice.get("finish_reason")})
        return {}
    try:
        out = json.loads(msg.get("content") or "")
    except json.JSONDecodeError:
        return {}
    return out if isinstance(out, dict) else {}
