"""GET /v1/comparisons/risk through the real app: two ordinary checks in one case."""

import dataclasses
from collections.abc import AsyncIterator

import httpx
import pytest

from latch.config import Settings
from latch.config.api import ApiSettings
from latch.contracts import FieldName
from latch.jobs.runner import drain
from latch.jobs.tests.helpers import FakeExtractor, MemoryStore
from latch.jobs.wiring import Deps, build_deps

from .helpers import client_for, new_document, start_check

pytestmark = pytest.mark.db


@pytest.fixture
def s(settings: Settings) -> Settings:
    return settings.model_copy(update={"api": ApiSettings(cookie_secure=False)})


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def deps(s: Settings, store: MemoryStore) -> Deps:
    return dataclasses.replace(build_deps(s), store=store)


@pytest.fixture
async def c(clean_db, s: Settings, deps: Deps) -> AsyncIterator[httpx.AsyncClient]:
    async with client_for(s, deps) as client:
        yield client


async def _checked(c, s, deps, store, extractor: FakeExtractor) -> str:
    r = await start_check(c, store)
    assert r.status_code == 202, r.text
    await drain(s, dataclasses.replace(deps, extractor=extractor))
    job = (await c.get(f"/v1/jobs/{r.json()['job_id']}")).json()
    assert job["status"] == "succeeded", job
    det: str = job["determination_id"]
    return det


async def test_updated_lease_with_a_lawful_bond_removes_the_bond_breach(c, s, deps, store):
    old_x = FakeExtractor()  # extraction_ok: $3,500 bond on $2,686.67 a month
    new_x = FakeExtractor(x=old_x.x.with_answers({FieldName.BOND_AMOUNT: "2000.00"}))
    old = await _checked(c, s, deps, store, old_x)
    new = await _checked(c, s, deps, store, new_x)

    r = await c.get("/v1/comparisons/risk", params={"old": old, "new": new})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    bond = [ch for ch in body["changes"] if ch["origin"] == "rule"]
    assert [(ch["kind"], ch["reason"]) for ch in bond] == [("removed", "rule_assessed")]
    assert bond[0]["old"]["flag_id"].startswith("rule:vic.bond.maximum@")
    assert body["direction"] == "improved" and body["removed"]["high"] == 1
    # the updated lease's full report is the same one a single check shows
    assert body["new_report"] == (await c.get(f"/v1/reports/{new}")).json()
    assert body["old_report"] == (await c.get(f"/v1/reports/{old}")).json()


async def test_same_lease_twice_changes_nothing(c, s, deps, store):
    old = await _checked(c, s, deps, store, FakeExtractor())
    new = await _checked(c, s, deps, store, FakeExtractor())
    body = (await c.get("/v1/comparisons/risk", params={"old": old, "new": new})).json()
    assert body["direction"] == "unchanged"
    assert body["removed"] == body["added"] == {"high": 0, "medium": 0, "low": 0}
    assert {ch["kind"] for ch in body["changes"]} <= {"remaining"}


async def test_another_cases_check_is_404_and_no_cookie_is_401(c, s, deps, store):
    old = await _checked(c, s, deps, store, FakeExtractor())
    owner = dict(c.cookies)
    c.cookies.clear()
    r = await c.get("/v1/comparisons/risk", params={"old": old, "new": old})
    assert (r.status_code, r.json()["code"]) == (401, "no_case")

    await new_document(c, store, upload=None)  # case B
    mine = await _checked(c, s, deps, store, FakeExtractor())
    r = await c.get("/v1/comparisons/risk", params={"old": old, "new": mine})
    assert (r.status_code, r.json()["code"]) == (404, "not_found")

    c.cookies.clear()
    c.cookies.update(owner)
    assert (await c.get("/v1/comparisons/risk", params={"old": old, "new": old})).status_code == 200
    r = await c.get("/v1/comparisons/risk", params={"old": old, "new": "nope"})
    assert r.status_code == 422
