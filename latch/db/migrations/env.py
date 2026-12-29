"""Alembic environment. Frozen after Phase 0 (shared surface).

One branch per partition. LATCH_MIGRATION_SCOPE=<partition> restricts autogenerate to
that partition's tables (see `make migration`). The URL comes from latch.config unless a
caller (the test plugin) sets sqlalchemy.url on the Alembic Config.
"""

import asyncio
import os
from typing import Any

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

import latch.db.models  # noqa: F401  — models/__init__ imports ALL partitions
from latch.config import get_settings
from latch.db.base import Base

config = context.config
SCOPE = os.environ.get("LATCH_MIGRATION_SCOPE")  # core | legal | clauses | evaluation


def _url() -> str:
    return config.get_main_option("sqlalchemy.url") or get_settings().core.database_url


def _partition_of(table_name: str) -> str | None:
    t = Base.metadata.tables.get(table_name)
    return None if t is None else t.info.get("partition")


def include_object(
    obj: Any, name: str | None, type_: str, reflected: bool, compare_to: Any
) -> bool:
    if type_ == "table" and name == "alembic_version":
        return False
    if SCOPE is None:
        return True
    table = name if type_ == "table" else getattr(getattr(obj, "table", None), "name", None)
    if table is None:
        return False
    # Tables in the DB but not in metadata (partition None) are ignored.
    return _partition_of(table) == SCOPE


def _configure(**kw: Any) -> None:
    context.configure(
        target_metadata=Base.metadata,
        include_object=include_object,
        compare_type=True,
        render_as_batch=False,
        **kw,
    )


def run_migrations_offline() -> None:
    _configure(url=_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def _run_sync(connection: Connection) -> None:
    _configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


async def _run_async() -> None:
    engine = create_async_engine(_url())
    try:
        async with engine.connect() as conn:
            await conn.run_sync(_run_sync)
            await conn.commit()
    finally:
        await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(_run_async())
