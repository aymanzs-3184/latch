"""Shared helpers for the API tests: the real app in-process, and the browser's steps.

The app runs with the wired (stub) sensors and an in-memory object store, so these tests
need Postgres only. `drain()` with the same Deps plays the worker.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx

from latch.api.main import create_app
from latch.config import Settings
from latch.contracts import FIXTURES_DIR, Locale, Report, ReportContext
from latch.contracts.ports import ReportComposer
from latch.jobs.tests.helpers import MemoryStore
from latch.jobs.wiring import Deps

PDF = (FIXTURES_DIR / "lease_sample.pdf").read_bytes()


@asynccontextmanager
async def client_for(settings: Settings, deps: Deps) -> AsyncIterator[httpx.AsyncClient]:
    """The real app behind an in-process HTTP client. Cookies persist like a browser's."""
    app = create_app(settings, deps)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c,
    ):
        yield c


async def new_document(
    c: httpx.AsyncClient, store: MemoryStore, *, upload: bytes | None = PDF
) -> httpx.Response:
    """POST /v1/documents, then the browser's direct upload (skipped if upload=None)."""
    r = await c.post(
        "/v1/documents",
        json={"filename": "l.pdf", "content_type": "application/pdf", "size_bytes": len(PDF)},
    )
    if r.status_code == 201 and upload is not None:
        key = r.json()["upload"]["url"].removeprefix("mem://")
        await store.put_bytes(key, upload, "application/pdf")
    return r


async def start_check(
    c: httpx.AsyncClient, store: MemoryStore, timeline: dict[str, str] | None = None
) -> httpx.Response:
    """A new document, uploaded, then POST .../checks."""
    doc = await new_document(c, store)
    assert doc.status_code == 201, doc.text
    body = {"timeline": timeline} if timeline else {}
    return await c.post(f"/v1/documents/{doc.json()['document_id']}/checks", json=body)


class CountingComposer:
    """Wraps the wired composer and counts compose() calls (to see the report cache work)."""

    def __init__(self, inner: ReportComposer) -> None:
        self.inner = inner
        self.calls: list[Locale] = []

    async def compose(self, ctx: ReportContext, locale: Locale) -> Report:
        self.calls.append(locale)
        return await self.inner.compose(ctx, locale)
