"""Every route through the real app: the plan's API test list (A1-A5).

Stub sensors + in-memory store; Postgres for the rows. drain() with the same Deps plays
the worker, so a test can take a check all the way to a report.
"""

import asyncio
import dataclasses
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from latch.config import Settings
from latch.config.api import ApiSettings
from latch.contracts import CASE_COOKIE, FIXTURES_DIR, FieldName, LeaseExtraction
from latch.db import repo
from latch.db.session import transaction
from latch.jobs.runner import drain
from latch.jobs.tests.helpers import FakeExtractor, MemoryStore
from latch.jobs.wiring import Deps, build_deps

from .helpers import PDF, CountingComposer, client_for, new_document, start_check

pytestmark = pytest.mark.db

SECRET = "John Citizen"  # stands in for anything a student or a lease might contain


@pytest.fixture
def s(settings: Settings) -> Settings:
    return settings.model_copy(update={"api": ApiSettings(cookie_secure=False)})


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def deps(s: Settings, store: MemoryStore) -> Deps:
    wired = build_deps(s)
    return dataclasses.replace(wired, store=store, composer=CountingComposer(wired.composer))


@pytest.fixture
async def c(clean_db, s: Settings, deps: Deps) -> AsyncIterator[httpx.AsyncClient]:
    async with client_for(s, deps) as client:
        yield client


def _problem(r: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert r.status_code == status, r.text
    assert r.headers["content-type"].startswith("application/problem+json")
    body: dict[str, Any] = r.json()
    assert body["code"] == code
    return body


async def _waiting_for_answers(
    c: httpx.AsyncClient, s: Settings, deps: Deps, store: MemoryStore, x: FakeExtractor
) -> tuple[str, Deps]:
    """Start a check whose extraction needs the student; run the worker to the pause."""
    deps = dataclasses.replace(deps, extractor=x)
    r = await start_check(c, store)
    assert r.status_code == 202, r.text
    await drain(s, deps)
    job_id: str = r.json()["job_id"]
    assert (await c.get(f"/v1/jobs/{job_id}")).json()["status"] == "needs_input"
    return job_id, deps


# --- health, cookie -------------------------------------------------------------------


async def test_healthz(c):
    r = await c.get("/healthz")
    assert r.status_code == 200 and r.json()["ok"] is True


async def test_no_cookie_is_401_problem(c):
    _problem(await c.get("/v1/jobs/00000000-0000-4000-8000-000000000001"), 401, "no_case")


async def test_create_document_sets_an_httponly_case_cookie(c):
    r = await new_document(c, MemoryStore(), upload=None)
    assert r.status_code == 201
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(f"{CASE_COOKIE}=")
    assert "HttpOnly" in cookie and "samesite=lax" in cookie.lower()
    assert r.json()["upload"]["method"] == "PUT"


# --- happy path -----------------------------------------------------------------------


async def test_happy_path_create_upload_check_poll_report(c, s, deps, store):
    r = await start_check(c, store)
    assert r.status_code == 202
    job = r.json()
    assert (job["status"], job["stage"], job["poll_after_ms"]) == ("queued", "render", 2000)

    await drain(s, deps)
    done = (await c.get(f"/v1/jobs/{job['job_id']}")).json()
    assert (done["status"], done["poll_after_ms"]) == ("succeeded", 0)

    r = await c.get(f"/v1/reports/{done['determination_id']}")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "private, max-age=300"
    assert r.json()["document_id"] == job["document_id"]


# --- upload guards --------------------------------------------------------------------


async def test_check_before_upload_is_409_upload_missing(c, store):
    doc = (await new_document(c, store, upload=None)).json()
    r = await c.post(f"/v1/documents/{doc['document_id']}/checks", json={})
    _problem(r, 409, "upload_missing")


async def test_check_with_wrong_size_upload_is_409_upload_mismatch(c, store):
    doc = (await new_document(c, store, upload=PDF[:-10])).json()
    r = await c.post(f"/v1/documents/{doc['document_id']}/checks", json={})
    _problem(r, 409, "upload_mismatch")


async def test_second_check_on_the_same_document_is_409(c, store):
    """A double-click must not queue (and pay for) the same lease twice."""
    doc = (await new_document(c, store)).json()
    url = f"/v1/documents/{doc['document_id']}/checks"
    assert (await c.post(url, json={})).status_code == 202
    _problem(await c.post(url, json={}), 409, "already_processed")


async def test_two_checks_at_the_same_instant_queue_one_job(c, store, clean_db):
    doc = (await new_document(c, store)).json()
    url = f"/v1/documents/{doc['document_id']}/checks"
    statuses = sorted(
        r.status_code for r in await asyncio.gather(*(c.post(url, json={}) for _ in range(5)))
    )
    assert statuses == [202, 409, 409, 409, 409]
    async with transaction(clean_db) as session:
        jobs = await session.execute(text("SELECT count(*) FROM jobs"))
        assert jobs.scalar_one() == 1


async def test_document_is_checked_once_even_after_it_finished(c, s, deps, store):
    r = await start_check(c, store)
    await drain(s, deps)
    url = f"/v1/documents/{r.json()['document_id']}/checks"
    _problem(await c.post(url, json={}), 409, "already_processed")


# --- IDOR: another case gets 404 for everything ---------------------------------------


async def test_other_case_gets_404_never_403(c, s, deps, store):
    r = await start_check(c, store)
    await drain(s, deps)
    job = (await c.get(f"/v1/jobs/{r.json()['job_id']}")).json()
    doc_id, job_id, det_id = job["document_id"], job["job_id"], job["determination_id"]
    owner = dict(c.cookies)

    c.cookies.clear()
    await new_document(c, store, upload=None)  # case B, with its own cookie
    attempts: list[tuple[str, str, dict[str, Any] | None]] = [
        ("POST", f"/v1/documents/{doc_id}/checks", {}),
        ("DELETE", f"/v1/documents/{doc_id}", None),
        ("GET", f"/v1/jobs/{job_id}", None),
        ("GET", f"/v1/jobs/{job_id}/review", None),
        ("POST", f"/v1/jobs/{job_id}/answers", {"answers": {}}),
        ("GET", f"/v1/reports/{det_id}", None),
    ]
    for method, url, body in attempts:
        r = await c.request(method, url, json=body)
        _problem(r, 404, "not_found")

    c.cookies.clear()
    c.cookies.update(owner)  # and case A still has everything
    assert (await c.get(f"/v1/reports/{det_id}")).status_code == 200


# --- review ---------------------------------------------------------------------------


async def test_review_is_409_unless_waiting(c, store):
    r = await start_check(c, store)
    _problem(await c.get(f"/v1/jobs/{r.json()['job_id']}/review"), 409, "not_awaiting_input")


async def test_review_lists_only_low_confidence_fields_with_their_page(c, s, deps, store):
    x = FakeExtractor("extraction_needs_input.json")  # bond_amount at 0.5
    job_id, _ = await _waiting_for_answers(c, s, deps, store, x)
    review = (await c.get(f"/v1/jobs/{job_id}/review")).json()

    [field] = review["fields"]
    bond = x.x.fields[FieldName.BOND_AMOUNT]
    page = bond.bbox.page if bond.bbox else 1
    doc_id = (await c.get(f"/v1/jobs/{job_id}")).json()["document_id"]
    assert (field["name"], field["kind"], field["confidence"]) == ("bond_amount", "money", 0.5)
    assert field["proposed_value"] == bond.value
    assert field["page_image_url"] == f"mem://derived/{doc_id}/page-{page}.png"
    assert field["options"] is None


# --- answers --------------------------------------------------------------------------


async def test_answer_requeues_and_the_check_finishes(c, s, deps, store, clean_db):
    job_id, deps = await _waiting_for_answers(
        c, s, deps, store, FakeExtractor("extraction_needs_input.json")
    )
    # answers are canonical strings (the web formats them); "3500" is canonicalised
    r = await c.post(f"/v1/jobs/{job_id}/answers", json={"answers": {"bond_amount": "3500"}})
    assert r.status_code == 202
    assert (r.json()["status"], r.json()["stage"]) == ("queued", "gate")

    await drain(s, deps)
    assert (await c.get(f"/v1/jobs/{job_id}")).json()["status"] == "succeeded"
    doc_id = uuid.UUID((await c.get(f"/v1/jobs/{job_id}")).json()["document_id"])
    x = await repo.load_extraction(clean_db, doc_id)
    assert x is not None
    bond = x.fields[FieldName.BOND_AMOUNT]
    assert (bond.value, bond.source) == ("3500.00", "user")


async def test_answer_for_a_field_not_under_review_is_422(c, s, deps, store):
    job_id, _ = await _waiting_for_answers(
        c, s, deps, store, FakeExtractor("extraction_needs_input.json")
    )
    r = await c.post(f"/v1/jobs/{job_id}/answers", json={"answers": {"rent_amount": "620"}})
    assert _problem(r, 422, "unknown_field")["detail"] == "rent_amount"


async def test_unreadable_money_is_422_and_never_echoed(c, s, deps, store):
    job_id, _ = await _waiting_for_answers(
        c, s, deps, store, FakeExtractor("extraction_needs_input.json")
    )
    r = await c.post(f"/v1/jobs/{job_id}/answers", json={"answers": {"bond_amount": SECRET}})
    assert _problem(r, 422, "invalid_value")["detail"] == "bond_amount"
    assert SECRET not in r.text


async def test_agreement_date_cannot_be_answered_null(c, s, deps, store):
    ok = LeaseExtraction.model_validate_json((FIXTURES_DIR / "extraction_ok.json").read_text())
    date_field = ok.fields[FieldName.AGREEMENT_DATE]
    missing = ok.model_copy(  # model is sure the date is absent → the student must give it
        update={
            "fields": {
                **ok.fields,
                FieldName.AGREEMENT_DATE: date_field.model_copy(
                    update={"value": None, "bbox": None, "found_in_text": None}
                ),
            }
        }
    )
    job_id, _ = await _waiting_for_answers(c, s, deps, store, FakeExtractor(x=missing))
    r = await c.post(f"/v1/jobs/{job_id}/answers", json={"answers": {"agreement_date": None}})
    assert _problem(r, 422, "invalid_value")["detail"] == "agreement_date"


async def test_answers_when_not_waiting_is_409(c, store):
    r = await start_check(c, store)
    r = await c.post(f"/v1/jobs/{r.json()['job_id']}/answers", json={"answers": {}})
    _problem(r, 409, "not_awaiting_input")


async def test_malformed_body_lists_paths_never_values(c):
    r = await c.post(
        "/v1/documents",
        json={"filename": SECRET * 20, "content_type": "text/html", "size_bytes": -1},
    )
    body = _problem(r, 422, "invalid_request")
    assert SECRET not in r.text and "text/html" not in r.text
    assert "body.size_bytes" in body["detail"]


# --- reports --------------------------------------------------------------------------


async def test_report_is_cached_per_locale(c, clean_db, s, deps, store):
    composer = deps.composer
    assert isinstance(composer, CountingComposer)
    r = await start_check(c, store)
    await drain(s, deps)  # the REPORT stage composes and caches the job's locale (en)
    det = (await c.get(f"/v1/jobs/{r.json()['job_id']}")).json()["determination_id"]
    assert composer.calls == ["en"]

    for _ in range(2):
        assert (await c.get(f"/v1/reports/{det}")).status_code == 200
        zh = await c.get(f"/v1/reports/{det}", params={"locale": "zh-Hans"})
        assert zh.status_code == 200
        assert zh.json()["locale"] == "en"
    # Only English copy exists, so zh-Hans is served the English report from the en row (P7.3).
    assert composer.calls == ["en"], "composed once, then served from the cache"
    assert await repo.get_cached_report(clean_db, uuid.UUID(det), "zh-Hans") is None


async def test_unknown_locale_is_422(c, s, deps, store):
    r = await start_check(c, store)
    await drain(s, deps)
    det = (await c.get(f"/v1/jobs/{r.json()['job_id']}")).json()["determination_id"]
    _problem(await c.get(f"/v1/reports/{det}", params={"locale": "xx"}), 422, "invalid_request")


# --- delete ---------------------------------------------------------------------------


async def test_delete_removes_files_and_rows(c, s, deps, store):
    r = await start_check(c, store)
    await drain(s, deps)
    job = (await c.get(f"/v1/jobs/{r.json()['job_id']}")).json()
    doc_id = job["document_id"]
    assert any(doc_id in k for k in store.objects)

    assert (await c.delete(f"/v1/documents/{doc_id}")).status_code == 204
    assert not any(doc_id in k for k in store.objects), "raw upload and page images go too"
    _problem(await c.get(f"/v1/reports/{job['determination_id']}"), 404, "not_found")
    _problem(await c.delete(f"/v1/documents/{doc_id}"), 404, "not_found")
