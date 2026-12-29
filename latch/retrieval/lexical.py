"""Lexical ranking, two ways (retrieval.md "BM25" note).

- `mode="bm25"`: **true BM25** (`rank_bm25.BM25Okapi`) over the date-filtered candidate
  chunks, computed in Python. The candidate set is every chunk in force on the date (a few
  thousand), which takes milliseconds.
- `mode="fts"`: Postgres full-text ranking (`ts_rank_cd` over the weighted `tsv` column).
  This is **not BM25** (no IDF saturation, no BM25 length normalisation), and is reported as
  "Postgres full-text ranking", never as BM25.

Both apply the **temporal filter in SQL, before ranking**, and both honour the
section-number shortcut: a query naming "s 44" / "section 44" puts that section first.

The ranking core (`tokenize`, `bm25_order`, `section_refs`) is pure and unit-tested; `rank`
does the one SQL read.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date
from typing import Final, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

# retrieval.md: `\bs(?:ection)?\.?\s*(\d+[A-Z]*)`
_SECTION_REF: Final = re.compile(r"\b(?:s|section)\.?\s*(\d+[A-Z]*)\b", re.IGNORECASE)
_TOKEN: Final = re.compile(r"[a-z0-9]+")
# Function words that carry no meaning for legal search. Short on purpose: "not", "must",
# "may" and "within" change what a provision means, so they stay.
STOPWORDS: Final = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "is",
        "it",
        "its",
        "my",
        "of",
        "on",
        "or",
        "our",
        "the",
        "their",
        "them",
        "they",
        "this",
        "to",
        "was",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
    }
)

Mode = Literal["bm25", "fts"]

# Candidates in force on :on — the temporal pre-filter, applied before any ranking. A NULL :on
# switches it off (the eval's no-filter ablation only), so every query is one fixed string.
# Each query below spells the filter out literally; a test checks each contains IN_FORCE.
IN_FORCE: Final = (
    "(CAST(:on AS date) IS NULL OR "
    "(valid_from <= CAST(:on AS date) AND (valid_to IS NULL OR CAST(:on AS date) < valid_to)))"
)
BM25_CANDIDATES: Final = (
    "SELECT id, section_id, heading || ' ' || body FROM legal_chunks WHERE "
    "(CAST(:on AS date) IS NULL OR "
    "(valid_from <= CAST(:on AS date) AND (valid_to IS NULL OR CAST(:on AS date) < valid_to))) "
    "ORDER BY act_id, section_id, valid_from, chunk_ix"
)
FTS_RANKED: Final = (
    "SELECT id FROM legal_chunks, to_tsquery('english', :q_or) AS q_or WHERE "
    "(CAST(:on AS date) IS NULL OR "
    "(valid_from <= CAST(:on AS date) AND (valid_to IS NULL OR CAST(:on AS date) < valid_to))) "
    "AND (tsv @@ q_or OR section_id = ANY(:named)) "
    "ORDER BY (section_id = ANY(:named)) DESC, ts_rank_cd(tsv, q_or) DESC, id LIMIT :limit"
)


def tokenize(value: str) -> list[str]:
    """Lower-case alphanumeric tokens without stopwords. `"s 44(1)"` → `["s", "44", "1"]`."""
    return [t for t in _TOKEN.findall(value.lower()) if t not in STOPWORDS]


def section_refs(query: str) -> list[str]:
    """Section ids the query names outright, in order: `"what does s 44 say"` → `["44"]`."""
    return list(dict.fromkeys(m.group(1).upper() for m in _SECTION_REF.finditer(query)))


def bm25_order(query: str, docs: Sequence[tuple[int, str, str]], *, limit: int) -> list[int]:
    """Chunk ids from `docs` = `[(id, section_id, text)]`, best BM25 first, at most `limit`.

    Chunks of a section the query names come first (in their BM25 order); chunks scoring 0
    (sharing no term with the query) are left out. Ties keep `docs` order, so a caller that
    sorts `docs` gets a deterministic ranking.
    """
    # Optional dependency (pyproject `retrieval` group).
    from rank_bm25 import (  # type: ignore[import-not-found, import-untyped, unused-ignore]  # noqa: PLC0415
        BM25Okapi,
    )

    if not docs:
        return []
    terms = tokenize(query)
    named = set(section_refs(query))
    corpus = [tokenize(body) for _id, _sid, body in docs]
    scores = BM25Okapi(corpus).get_scores(terms) if terms else [0.0] * len(docs)
    ranked = sorted(
        range(len(docs)),
        key=lambda i: (docs[i][1] not in named, -float(scores[i]), i),
    )
    return [docs[i][0] for i in ranked if docs[i][1] in named or float(scores[i]) > 0.0][:limit]


async def rank(
    sm: async_sessionmaker[AsyncSession],
    query: str,
    on: date | None,
    *,
    limit: int,
    mode: Mode = "bm25",
) -> list[int]:
    """`legal_chunks.id`s in force on `on`, best lexical match first.

    `on=None` switches the temporal filter off: only the eval's "hybrid minus temporal filter"
    ablation does that, to show the wrong-era hits the filter prevents.
    """
    async with sm() as session:
        if mode == "bm25":
            rows = (await session.execute(text(BM25_CANDIDATES), {"on": on})).all()
            return bm25_order(query, [(r[0], r[1], r[2]) for r in rows], limit=limit)
        params = {"on": on, "q_or": _or_query(query), "named": section_refs(query), "limit": limit}
        rows = (await session.execute(text(FTS_RANKED), params)).all()
        return [r[0] for r in rows]


def _or_query(query: str) -> str:
    """`"bond lodge days"` → `"bond | lodge | days"` for `to_tsquery`: any term may match.

    Tokens are alphanumeric only, so nothing in the query can reach tsquery syntax.
    """
    return " | ".join(dict.fromkeys(tokenize(query))) or "''"


__all__ = [
    "BM25_CANDIDATES",
    "FTS_RANKED",
    "IN_FORCE",
    "STOPWORDS",
    "Mode",
    "bm25_order",
    "rank",
    "section_refs",
    "tokenize",
]
