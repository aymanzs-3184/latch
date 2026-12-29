"""`HybridRetriever` — date-filtered hybrid search over the Act (retrieval.md "Search").

    query ─ expand ─┬─ lexical.rank (BM25 or Postgres FTS) ─┐
                    └─ embed ─ dense.rank (pgvector, exact) ─┴─ per-section ─ rrf ─ hydrate

Both rankers filter to the chunks **in force on the date before ranking**, so a 2019 question
cannot be answered with 2021 text. Rankings are over chunks; each is collapsed to sections
(a section ranks where its best chunk ranks) before reciprocal rank fusion, so `k` hits are `k`
different sections.

A hit carries the **whole section** as it stood on that date (`SectionText`, built exactly as
`latch.legal.citations.SqlCitationResolver` builds it), plus each ranker's rank, so a caller
can see why it was retrieved. The retriever ranks and nothing more: it never decides legality
(CLAUDE.md "the model is a sensor").

The `use_*` switches exist for the evaluation's ablations (`eval/run_eval.py`); the product
uses the defaults.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.config.retrieval import RetrievalSettings
from latch.contracts import RetrievalHit, SectionText
from latch.contracts.types import SectionId
from latch.db.models.legal import ActSection, LegalChunk, SectionInterval
from latch.db.session import transaction
from latch.retrieval import dense, expand, fuse, lexical
from latch.retrieval.embed import Embedder

# A section over one interval. Within one date only one interval per section is in force; the
# no-temporal-filter ablation can return several, which is the point of that ablation.
SectionKey = tuple[str, str, date]  # (act_id, section_id, valid_from)


def collapse(chunk_ids: Sequence[int], owner: dict[int, SectionKey]) -> list[SectionKey]:
    """A chunk ranking → a section ranking: each section at its best chunk's position."""
    return list(dict.fromkeys(owner[i] for i in chunk_ids if i in owner))


class HybridRetriever:
    """The `Retriever` port (latch.contracts.ports), over `legal_chunks`."""

    def __init__(
        self,
        sm: async_sessionmaker[AsyncSession],
        embedder: Embedder | None,
        settings: RetrievalSettings,
        *,
        use_lexical: bool = True,
        use_dense: bool = True,
        use_expansion: bool = True,
        use_temporal_filter: bool = True,
        lexical_mode: lexical.Mode | None = None,
    ) -> None:
        if not (use_lexical or use_dense):
            raise ValueError("at least one ranker is needed")
        if use_dense and embedder is None:
            raise ValueError("dense ranking needs an embedder")
        self.sm = sm
        self.embedder = embedder
        self.s = settings
        self.use_lexical = use_lexical
        self.use_dense = use_dense
        self.use_expansion = use_expansion
        self.use_temporal_filter = use_temporal_filter
        self.lexical_mode: lexical.Mode = lexical_mode or settings.lexical_mode

    async def search(self, query: str, on: date, k: int = 8) -> list[RetrievalHit]:
        """The `k` sections that best match `query` among those in force on `on`."""
        when = on if self.use_temporal_filter else None
        limit = max(self.s.candidates, k)
        rankings: dict[str, list[int]] = {}
        if self.use_lexical:
            terms = expand.expand(query) if self.use_expansion else query
            rankings["lexical"] = await lexical.rank(
                self.sm, terms, when, limit=limit, mode=self.lexical_mode
            )
        if self.use_dense:
            assert self.embedder is not None  # checked in __init__
            [vector] = self.embedder.embed([query])
            rankings["dense"] = await dense.rank(self.sm, vector, when, limit=limit)

        owner = await self._owners({i for ids in rankings.values() for i in ids})
        by_section = {name: collapse(ids, owner) for name, ids in rankings.items()}
        fused = fuse.rrf(list(by_section.values()), k=self.s.rrf_k)[:k]
        ranks = {
            name: {key: r for r, key in enumerate(keys, start=1)}
            for name, keys in by_section.items()
        }
        texts = await self._sections([key for key, _score in fused])
        return [
            RetrievalHit(
                section=texts[key],
                score=score,
                lexical_rank=ranks.get("lexical", {}).get(key),
                dense_rank=ranks.get("dense", {}).get(key),
            )
            for key, score in fused
            if key in texts
        ]

    async def _owners(self, chunk_ids: set[int]) -> dict[int, SectionKey]:
        if not chunk_ids:
            return {}
        query = select(
            LegalChunk.id, LegalChunk.act_id, LegalChunk.section_id, LegalChunk.valid_from
        ).where(LegalChunk.id.in_(chunk_ids))
        async with transaction(self.sm) as session:
            return {r[0]: (r[1], r[2], r[3]) for r in await session.execute(query)}

    async def _sections(self, keys: Sequence[SectionKey]) -> dict[SectionKey, SectionText]:
        """Whole-section text per key, the way `SqlCitationResolver` builds it."""
        if not keys:
            return {}
        query = (
            select(ActSection, SectionInterval)
            .join(
                SectionInterval,
                (SectionInterval.act_id == ActSection.act_id)
                & (SectionInterval.section_id == ActSection.section_id)
                & (SectionInterval.first_ver == ActSection.version_label),
            )
            .where(
                tuple_(
                    SectionInterval.act_id, SectionInterval.section_id, SectionInterval.valid_from
                ).in_(list(keys))
            )
        )
        async with transaction(self.sm) as session:
            rows = (await session.execute(query)).all()
        return {
            (interval.act_id, interval.section_id, interval.valid_from): SectionText(
                act_id=section.act_id,
                section_id=SectionId(section.section_id),
                heading=section.heading,
                body=section.body,
                version_no=_numeric(section.version_label),
                valid_from=interval.valid_from,
                valid_to=interval.valid_to,
                text_sha=interval.text_sha,
            )
            for section, interval in rows
        }


def _numeric(version_label: str) -> int:
    """`"079A"` → 79: `SectionText.version_no` is an int (same rule as latch.legal.citations)."""
    digits = "".join(c for c in version_label if c.isdigit())
    return int(digits) if digits else 0


__all__ = ["HybridRetriever", "SectionKey", "collapse"]
