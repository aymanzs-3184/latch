import base64
import json
import os
from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr
from tenacity import wait_none

from latch.config.extraction import ExtractionSettings
from latch.extraction.errors import VlmUnavailable
from latch.extraction.prompts import load_prompt
from latch.extraction.render import render
from latch.extraction.schema import SCHEMA
from latch.extraction.tests.pdfgen import LEASE_LINES, Page, build_pdf
from latch.extraction.vlm.openai_client import OpenAIClient

URL = "https://api.openai.com/v1/chat/completions"
SETTINGS = ExtractionSettings(
    mode="live", model_id="gpt-test-2025-01-01", api_key=SecretStr("sk-x")
)
OUT = {"is_residential_rental_agreement": True}


def _ok(content: object = OUT, finish: str = "stop", refusal: str | None = None) -> httpx.Response:
    msg = {"role": "assistant", "content": json.dumps(content), "refusal": refusal}
    return httpx.Response(
        200,
        json={
            "choices": [{"message": msg, "finish_reason": finish}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 50},
        },
    )


def _client() -> OpenAIClient:
    c = OpenAIClient(SETTINGS)
    c._wait = wait_none()  # no real sleeping between retries in tests
    return c


async def _call(c: OpenAIClient, texts=("PAGE ONE TEXT", None)) -> dict[str, Any]:
    return await c.complete_json(
        images_png=[b"\x89PNG-1", b"\x89PNG-2"],
        page_texts=list(texts),
        prompt="SYSTEM PROMPT",
        schema=SCHEMA,
        temperature=0.2,
        sample_index=0,
        document_sha256="abc",
    )


@respx.mock
async def test_request_shape():
    route = respx.post(URL).mock(return_value=_ok())
    assert await _call(_client()) == OUT
    req = route.calls.last.request
    assert req.headers["Authorization"] == "Bearer sk-x"
    body = json.loads(req.content)
    assert body["model"] == "gpt-test-2025-01-01"
    assert body["temperature"] == 0.2
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA
    assert body["messages"][0] == {"role": "system", "content": "SYSTEM PROMPT"}
    parts = body["messages"][1]["content"]
    images = [p["image_url"]["url"] for p in parts if p["type"] == "image_url"]
    assert images == [
        "data:image/png;base64," + base64.b64encode(b"\x89PNG-1").decode(),
        "data:image/png;base64," + base64.b64encode(b"\x89PNG-2").decode(),
    ]
    texts = [p["text"] for p in parts if p["type"] == "text"]
    # page 1 has a text layer, page 2 (a scan) is image-only
    assert texts == ["Page 1:", '<page_text page="1">\nPAGE ONE TEXT\n</page_text>', "Page 2:"]


@respx.mock
@pytest.mark.parametrize(
    "resp",
    [
        _ok(refusal="I can't help with that"),
        _ok(finish="length"),
        httpx.Response(
            200, json={"choices": [{"message": {"content": "not json"}, "finish_reason": "stop"}]}
        ),
        httpx.Response(200, json={"choices": []}),
        _ok(content=["a", "list"]),
    ],
)
async def test_unusable_responses_become_empty(resp):
    respx.post(URL).mock(return_value=resp)
    assert await _call(_client()) == {}


@respx.mock
async def test_retries_rate_limit_then_succeeds():
    route = respx.post(URL).mock(side_effect=[httpx.Response(429), httpx.Response(503), _ok()])
    assert await _call(_client()) == OUT
    assert route.call_count == 3


@respx.mock
async def test_timeouts_retried_then_unavailable():
    route = respx.post(URL).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(VlmUnavailable):
        await _call(_client())
    assert route.call_count == 4


@respx.mock
async def test_client_errors_not_retried():
    route = respx.post(URL).mock(return_value=httpx.Response(401))
    with pytest.raises(httpx.HTTPStatusError):
        await _call(_client())
    assert route.call_count == 1


@pytest.mark.parametrize("kw", [{"model_id": ""}, {"api_key": None}, {"api_key": SecretStr("")}])
def test_refuses_to_start_without_config(kw):
    with pytest.raises(ValueError, match="MODEL_ID"):
        OpenAIClient(SETTINGS.model_copy(update=kw))


@pytest.mark.network
async def test_live_smoke():
    """Real call. Needs LATCH_EXTRACTION__API_KEY / __MODEL_ID. Never runs in CI."""
    key, model = (
        os.environ.get("LATCH_EXTRACTION__API_KEY"),
        os.environ.get("LATCH_EXTRACTION__MODEL_ID"),
    )
    if not key or not model:
        pytest.skip("no live credentials")
    png = render(build_pdf([Page(LEASE_LINES)]), "application/pdf", dpi=100).images_png[0]
    c = OpenAIClient(ExtractionSettings(mode="live", model_id=model, api_key=SecretStr(key)))
    out = await c.complete_json(
        images_png=[png], page_texts=["\n".join(LEASE_LINES)], prompt=load_prompt("extract_v1"),
        schema=SCHEMA, temperature=0.2, sample_index=0, document_sha256="smoke",
    )  # fmt: skip
    assert out["is_residential_rental_agreement"] is True
    assert out["rent_amount"]["as_printed"] == "$2,686.67"
