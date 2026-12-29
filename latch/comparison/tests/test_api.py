from collections.abc import AsyncIterator
from threading import Lock
from typing import Any

import httpx
from fastapi import FastAPI

from latch.api.main import create_app as create_main
from latch.comparison import api
from latch.comparison.api import create_app
from latch.comparison.semantic import ModelUnavailable
from latch.config import Settings

from .test_service import request, service


async def post(app: FastAPI, body: dict[str, Any], **kwargs: Any) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        return await c.post("/v1/comparisons", json=body, **kwargs)


async def test_real_pdf_route_needs_no_login_cookie_database_or_paid_model():
    app = create_app()
    app.state.comparison_service = service()
    text = "1. Rental provider Alex Example and renter Sam Example\n2. Rent is $500 per week."
    response = await post(app, request(text, text.replace("500", "550")).model_dump())
    assert response.status_code == 200
    assert response.json()["counts"]["modified"] == 1
    assert response.headers["cache-control"] == "no-store"
    assert "set-cookie" not in response.headers
    assert not hasattr(app.state, "sm")


async def test_validation_errors_do_not_echo_private_input():
    response = await post(create_app(), {"old": {"filename": "PRIVATE_NAME"}, "new": {}})
    assert response.status_code == 422
    assert "PRIVATE_NAME" not in response.text


async def test_bounded_body_including_chunked_requests(monkeypatch):
    monkeypatch.setattr(api, "MAX_BODY_BYTES", 20)

    async def chunks() -> AsyncIterator[bytes]:
        yield b'{"old":"'
        yield b"x" * 30

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
    ) as c:
        response = await c.post(
            "/v1/comparisons", content=chunks(), headers={"content-type": "application/json"}
        )
    assert response.status_code == 413
    assert response.json()["code"] == "comparison_too_large"


async def test_model_not_prepared_is_an_actionable_error():
    class Missing:
        lock = Lock()

        def compare(self, body):
            raise ModelUnavailable

    app = create_app()
    app.state.comparison_service = Missing()
    body = request(
        "Some synthetic lease wording for the rental provider.",
        "Some synthetic lease wording for the renter.",
    )
    response = await post(app, body.model_dump())
    assert response.status_code == 503
    assert response.json()["code"] == "comparison_model_unavailable"
    assert not app.state.comparison_service.lock.locked()


async def test_busy_server_returns_retry_without_queueing_or_storing_request():
    app = create_app()
    app.state.comparison_service = service()
    app.state.comparison_service.lock.acquire()
    body = request(
        "Synthetic old lease with some sample text.",
        "Synthetic updated lease with some sample text.",
    )
    response = await post(app, body.model_dump())
    assert response.status_code == 429
    assert response.headers["retry-after"] == "3"


async def test_cross_site_browser_request_is_rejected():
    response = await post(create_app(), {}, headers={"sec-fetch-site": "cross-site"})
    assert response.status_code == 403


async def test_new_route_is_also_on_main_api():
    assert "/v1/comparisons" in create_main(Settings()).openapi()["paths"]
