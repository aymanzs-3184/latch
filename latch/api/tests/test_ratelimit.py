"""Rate limits: the per-IP bucket (unit) and all three limits through the real app (DB)."""

import dataclasses
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from starlette.requests import Request

from latch.api import ratelimit
from latch.api.ratelimit import IpBucket, client_ip
from latch.config import Settings
from latch.config.api import ApiSettings
from latch.contracts import CASE_COOKIE, FIXTURES_DIR
from latch.db.session import transaction
from latch.jobs.tests.helpers import MemoryStore
from latch.jobs.wiring import build_deps

from .helpers import client_for, new_document, start_check

PDF = (FIXTURES_DIR / "lease_sample.pdf").read_bytes()


# --- the bucket -----------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def test_bucket_allows_the_hourly_amount_then_blocks():
    bucket = IpBucket(per_hour=3, clock=Clock())
    assert [bucket.take("a") for _ in range(3)] == [None, None, None]
    wait = bucket.take("a")
    assert wait is not None and wait == pytest.approx(1200)  # one token per 20 minutes


def test_bucket_refills_over_time():
    clock = Clock()
    bucket = IpBucket(per_hour=3, clock=clock)
    for _ in range(3):
        bucket.take("a")
    clock.t += 1199
    assert bucket.take("a") is not None
    clock.t += 1
    assert bucket.take("a") is None


def test_bucket_keys_are_independent():
    bucket = IpBucket(per_hour=1, clock=Clock())
    assert bucket.take("a") is None
    assert bucket.take("a") is not None
    assert bucket.take("b") is None


def test_bucket_forgets_idle_ips(monkeypatch):
    monkeypatch.setattr(ratelimit, "PRUNE_ABOVE", 2)
    clock = Clock()
    bucket = IpBucket(per_hour=1, clock=clock)
    for ip in ("a", "b", "c"):
        bucket.take(ip)
    clock.t += 3600  # everyone has refilled
    bucket.take("d")
    assert set(bucket._buckets) == {"d"}


# --- which IP -------------------------------------------------------------------------


def _request(headers: dict[str, str], peer: str = "10.0.0.9") -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": (peer, 1234),
    }
    return Request(scope)


def test_peer_address_by_default_even_if_a_header_is_sent():
    r = _request({"X-Real-IP": "1.2.3.4"})
    assert client_ip(r, ApiSettings()) == "10.0.0.9"  # header not trusted unless configured


def test_configured_header_wins_first_entry_of_a_list():
    s = ApiSettings(client_ip_header="X-Forwarded-For")
    assert client_ip(_request({"X-Forwarded-For": "1.2.3.4, 10.0.0.1"}), s) == "1.2.3.4"
    assert client_ip(_request({}), s) == "10.0.0.9"  # header missing: fall back


# --- through the app ------------------------------------------------------------------


def _settings(base: Settings, **api: Any) -> Settings:
    return base.model_copy(update={"api": ApiSettings(cookie_secure=False, **api)})


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@asynccontextmanager
async def _client(s: Settings, store: MemoryStore) -> AsyncIterator[httpx.AsyncClient]:
    async with client_for(s, dataclasses.replace(build_deps(s), store=store)) as c:
        yield c


@pytest.mark.db
async def test_documents_per_ip_429_with_retry_after(clean_db, settings, store):
    s = _settings(settings, rate_limit_documents_per_hour=2)
    async with _client(s, store) as c:
        assert (await new_document(c, store)).status_code == 201
        assert (await new_document(c, store)).status_code == 201
        c.cookies.clear()  # a fresh case doesn't get round the IP limit
        r = await new_document(c, store)
        assert r.status_code == 429
        assert r.headers["content-type"].startswith("application/problem+json")
        assert r.json()["code"] == "rate_limited"
        assert int(r.headers["Retry-After"]) == 1800  # one document per 30 minutes
        assert CASE_COOKIE not in r.cookies, "a refused request must not create a case"


@pytest.mark.db
async def test_checks_per_case_429_and_other_cases_unaffected(clean_db, settings, store):
    s = _settings(settings, rate_limit_checks_per_hour=2)
    async with _client(s, store) as c:
        assert (await start_check(c, store)).status_code == 202
        assert (await start_check(c, store)).status_code == 202
        r = await start_check(c, store)
        assert r.status_code == 429 and r.json()["code"] == "rate_limited"
        assert 3500 <= int(r.headers["Retry-After"]) <= 3600  # oldest check frees in ~1 h

        c.cookies.clear()  # another student (new case) is not blocked
        assert (await start_check(c, store)).status_code == 202


@pytest.mark.db
async def test_global_budget_503_for_everyone(clean_db, settings, store):
    s = _settings(settings, daily_check_budget=2, rate_limit_checks_per_hour=100)
    async with _client(s, store) as c:
        for _ in range(2):
            c.cookies.clear()
            assert (await start_check(c, store)).status_code == 202
        c.cookies.clear()
        r = await start_check(c, store)
        assert r.status_code == 503 and r.json()["code"] == "over_budget"


@pytest.mark.db
async def test_refused_check_queues_nothing(clean_db, settings, store, sm):
    s = _settings(settings, daily_check_budget=0)
    async with _client(s, store) as c:
        r = await start_check(c, store)
        assert r.status_code == 503
    async with transaction(sm) as session:
        assert (await session.execute(text("SELECT count(*) FROM jobs"))).scalar_one() == 0
