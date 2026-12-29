"""Dense ranking with pgvector (retrieval.md "Search").

`embedding <=> :q` is cosine distance; vectors are L2-normalised by `embed.py`, so the order is
the same as by dot product. The temporal filter is applied first, as in the lexical ranker.

**Exact, not approximate, on purpose.** The HNSW index searches approximately and filters
*afterwards*: it fetches `hnsw.ef_search` (default 40) nearest chunks of *any* date and only then
drops those not in force. With every version of the Act in one table, most of those are from
the wrong date, so a `LIMIT 50` query silently returns far fewer than 50, and which ones depends
on index build order. Instead the date-filtered set (the chunks in force on one day, a few
thousand) is materialised first and ranked exactly: a few milliseconds, complete, and
deterministic, so the evaluation is reproducible. The HNSW index (retrieval.md "Table") stays
for unfiltered use.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

# Filter first (MATERIALIZED keeps the planner off the HNSW index), then rank exactly.
NEAREST: Final = (
    "WITH candidates AS MATERIALIZED (SELECT id, embedding FROM legal_chunks WHERE "
    "(CAST(:on AS date) IS NULL OR "
    "(valid_from <= CAST(:on AS date) AND (valid_to IS NULL OR CAST(:on AS date) < valid_to)))"
    ") SELECT id FROM candidates ORDER BY embedding <=> CAST(:q AS vector), id LIMIT :limit"
)


def vector_literal(vector: Sequence[float]) -> str:
    """pgvector's text form, `[0.1,0.2,…]`, for binding as a string and casting to vector."""
    return "[" + ",".join(f"{x:.8g}" for x in vector) + "]"


async def rank(
    sm: async_sessionmaker[AsyncSession],
    query_vector: Sequence[float],
    on: date | None,
    *,
    limit: int,
) -> list[int]:
    """`legal_chunks.id`s in force on `on`, nearest to `query_vector` first (exact search).

    `on=None` switches the temporal filter off (the eval's ablation only).
    """
    params = {"on": on, "q": vector_literal(query_vector), "limit": limit}
    async with sm() as session:
        rows = (await session.execute(text(NEAREST), params)).all()
    return [r[0] for r in rows]


__all__ = ["NEAREST", "rank", "vector_literal"]
