"""pytest plugin for database tests. Registered by the root conftest.py.

Fixtures:
    pg_url    session  LATCH_TEST_DATABASE_URL or ...localhost:5433/latch_test; creates the DB
    migrated  session  runs `alembic upgrade heads` once per session
    settings  function Settings pointed at the test database (env="test")
    sm        function async_sessionmaker on the test database
    clean_db  function TRUNCATEs every non-legal table first, then yields sm

DB tests are marked `@pytest.mark.db`; this plugin lets them reach loopback plus the
configured test database and object store hosts (in GitLab CI those are the `postgres` and
`minio` service containers, not localhost). Nothing else: still no real network.
"""

import asyncio
import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.config import Settings
from latch.config.core import CoreSettings
from latch.db.base import Base
from latch.db.session import dispose_engines, make_sessionmaker, transaction

DEFAULT_TEST_URL: Final = "postgresql+asyncpg://latch:latch@localhost:5433/latch_test"
LOOPBACK: Final = ["127.0.0.1", "::1", "localhost"]
REPO_ROOT: Final = Path(__file__).resolve().parents[2]


def service_hosts() -> list[str]:
    """Loopback, plus the hosts of the test database and object store when they're set
    elsewhere (CI service containers). Read from the same env vars the tests use."""
    hosts = list(LOOPBACK)
    urls = [
        os.environ.get("LATCH_TEST_DATABASE_URL", DEFAULT_TEST_URL),
        os.environ.get("LATCH_CORE__OBJECT_STORE_ENDPOINT", ""),
    ]
    for url in urls:
        host = urlsplit(url).hostname
        if host and host not in hosts:
            hosts.append(host)
    return hosts


def pytest_configure(config: pytest.Config) -> None:
    """Tests never read the developer's `.env`.

    A local `.env` that runs the app for real (e.g. `LATCH_EXTRACTION__MODE=live`) would
    otherwise reach every `Settings()` a test builds: stub-contract tests would get the live
    extractor, and DB tests that drain the queue would call the real model. Tests that are
    about `.env` handling pass `_env_file=` explicitly, or switch it back on for one test with
    `monkeypatch.setitem(Settings.model_config, "env_file", ".env")`.
    """
    Settings.model_config["env_file"] = None


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """DB tests may reach the service hosts only. On Windows, asyncio's event loop needs a
    loopback socketpair, so every test gets loopback (still no real network)."""
    for item in items:
        if item.get_closest_marker("allow_hosts") is not None:
            continue
        if item.get_closest_marker("db") is not None:
            item.add_marker(pytest.mark.allow_hosts(service_hosts()))
        elif sys.platform == "win32":
            item.add_marker(pytest.mark.allow_hosts(LOOPBACK))


async def _ensure_database(url: str) -> None:
    u = make_url(url)
    conn = await asyncpg.connect(
        user=u.username,
        password=u.password,
        host=u.host,
        port=u.port,
        database="postgres",
    )
    try:
        exists = await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", u.database)
        if not exists:
            await conn.execute(f'CREATE DATABASE "{u.database}"')
    finally:
        await conn.close()


@pytest.fixture(scope="session")
async def pg_url() -> str:
    url = os.environ.get("LATCH_TEST_DATABASE_URL", DEFAULT_TEST_URL)
    await _ensure_database(url)
    return url


def alembic_config(url: str) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "latch" / "db" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


@pytest.fixture(scope="session")
async def migrated(pg_url: str) -> AsyncIterator[str]:
    # env.py calls asyncio.run(), so run Alembic in a worker thread.
    await asyncio.to_thread(command.upgrade, alembic_config(pg_url), "heads")
    yield pg_url
    await dispose_engines()


@pytest.fixture
def settings(pg_url: str) -> Settings:
    return Settings(core=CoreSettings(env="test", database_url=pg_url))


@pytest.fixture
async def sm(migrated: str, settings: Settings) -> async_sessionmaker[AsyncSession]:
    return make_sessionmaker(settings)


def _truncatable() -> list[str]:
    return sorted(t.name for t in Base.metadata.sorted_tables if t.info.get("partition") != "legal")


@pytest.fixture
async def clean_db(
    sm: async_sessionmaker[AsyncSession],
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """TRUNCATE every non-legal table ... RESTART IDENTITY CASCADE before the test.

    Use for anything multi-connection (worker claim tests). TRUNCATE does not fire the
    row-level append-only trigger on audit_events, so no trigger juggling is needed.
    """
    tables = ", ".join(_truncatable())
    async with transaction(sm) as s:
        await s.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    yield sm
