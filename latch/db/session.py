"""Engines and sessionmakers. Stores get a sessionmaker at construction and open one
transaction() per public method; no session ever crosses a folder boundary."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from latch.config import Settings

_engines: dict[str, AsyncEngine] = {}


def make_engine(s: Settings) -> AsyncEngine:
    """One engine per database URL per process."""
    url = s.core.database_url
    if url not in _engines:
        _engines[url] = create_async_engine(url, pool_size=s.core.db_pool_size, pool_pre_ping=True)
    return _engines[url]


def make_sessionmaker(s: Settings) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(make_engine(s), expire_on_commit=False)


async def dispose_engines() -> None:
    """Close every pooled connection (tests, shutdown)."""
    for e in list(_engines.values()):
        await e.dispose()
    _engines.clear()


@asynccontextmanager
async def transaction(sm: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    async with sm() as session, session.begin():
        yield session
