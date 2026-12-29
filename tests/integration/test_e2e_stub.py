"""Phase 0 exit criterion (`make e2e-stub`) — must always pass on main.

All stubs: upload lease_sample.pdf through a real presigned PUT to MinIO -> start a check ->
drain the worker -> job succeeded -> the report validates as a `Report`.
Needs `make dev-up` (postgres + minio).
"""

from collections.abc import AsyncIterator

import httpx
import pytest

from latch.api.main import create_app
from latch.config import Settings
from latch.config.api import ApiSettings
from latch.config.core import CoreSettings
from latch.contracts import (
    CASE_COOKIE,
    FIXTURES_DIR,
    CreateDocumentResponse,
    JobStatus,
    JobView,
    Report,
    Stage,
)
from latch.jobs.runner import drain
from latch.jobs.wiring import Deps, build_deps, stub_names

pytestmark = pytest.mark.db


@pytest.fixture
def settings(pg_url: str) -> Settings:
    # Plain-http test client, so the case cookie can't be Secure here.
    return Settings(
        core=CoreSettings(env="test", database_url=pg_url),
        api=ApiSettings(cookie_secure=False),
    )


@pytest.fixture
def deps(settings: Settings) -> Deps:
    return build_deps(settings)


@pytest.fixture
async def client(clean_db, settings: Settings, deps: Deps) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings, deps)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c,
    ):
        yield c


async def test_upload_to_report_through_stubs(
    client: httpx.AsyncClient, settings: Settings, deps: Deps
):
    assert stub_names(deps), "e2e-stub is meant to run with Phase 0 stubs wired"
    pdf = (FIXTURES_DIR / "lease_sample.pdf").read_bytes()

    # 1. create the document -> presigned PUT + case cookie
    r = await client.post(
        "/v1/documents",
        json={"filename": "lease.pdf", "content_type": "application/pdf", "size_bytes": len(pdf)},
    )
    assert r.status_code == 201, r.text
    assert CASE_COOKIE in r.cookies
    created = CreateDocumentResponse.model_validate(r.json())

    # 2. the browser's direct upload to the object store
    async with httpx.AsyncClient() as raw:
        put = await raw.put(created.upload.url, content=pdf, headers=created.upload.headers)
    assert put.status_code == 200, put.text

    # 3. start the check
    r = await client.post(f"/v1/documents/{created.document_id}/checks", json={})
    assert r.status_code == 202, r.text
    job = JobView.model_validate(r.json())
    assert job.status is JobStatus.QUEUED

    # 4. run the worker until the queue is empty
    assert await drain(settings, deps) == 1

    # 5. the job finished
    r = await client.get(f"/v1/jobs/{job.job_id}")
    assert r.status_code == 200, r.text
    done = JobView.model_validate(r.json())
    assert done.status is JobStatus.SUCCEEDED, done
    assert done.stage is Stage.DONE
    assert done.determination_id is not None

    # 6. the report validates against the contract
    r = await client.get(f"/v1/reports/{done.determination_id}", params={"locale": "en"})
    assert r.status_code == 200, r.text
    report = Report.model_validate(r.json())
    assert report.document_id == created.document_id
    assert report.not_checked

    # 7. and the student can delete everything
    r = await client.delete(f"/v1/documents/{created.document_id}")
    assert r.status_code == 204, r.text
    r = await client.get(f"/v1/reports/{done.determination_id}")
    assert r.status_code == 404


async def test_other_case_cannot_see_the_job(client: httpx.AsyncClient):
    pdf_len = (FIXTURES_DIR / "lease_sample.pdf").stat().st_size
    r = await client.post(
        "/v1/documents",
        json={"filename": "a.pdf", "content_type": "application/pdf", "size_bytes": pdf_len},
    )
    doc_id = r.json()["document_id"]
    client.cookies.clear()
    r = await client.post(f"/v1/documents/{doc_id}/checks", json={})
    assert r.status_code == 401
    client.cookies.set(CASE_COOKIE, "not-a-real-token")
    r = await client.post(f"/v1/documents/{doc_id}/checks", json={})
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("application/problem+json")
