"""Build and refresh `legal_chunks` (retrieval.md RT1).

Input is the temporal corpus `latch.legal` already loaded: every `section_intervals` row,
joined to its text in `act_sections` (the version where that wording first appeared, as
`LegalStore.section_at` does). Each interval is chunked (`chunk.py`), embedded (`embed.py`) and
written with the interval's validity.

**Incremental.** A chunk is identified by `(act_id, section_id, valid_from, chunk_ix)` and its
content by `content_sha` + `valid_to`. A refresh deletes rows that are no longer wanted, inserts
new ones, and leaves identical rows alone, so loading one new version of the Act re-embeds only
the sections that changed (and closes the old interval's `valid_to`). Identical chunk text
across intervals is embedded once per run.

Logs ids and counts only, never legal text (CLAUDE.md "no document text in logs" — legislation
is public, but the rule is kept uniform).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.db.models.legal import ActSection, LegalChunk, SectionInterval
from latch.db.session import transaction
from latch.retrieval.chunk import Chunk, chunk_all
from latch.retrieval.embed import Embedder

log = logging.getLogger(__name__)

INSERT_BATCH = 500

ChunkKey = tuple[str, str, date, int]  # (act_id, section_id, valid_from, chunk_ix)


@dataclass(frozen=True, slots=True)
class IndexReport:
    """What a build/refresh did. Counts of chunks, and how many texts were embedded."""

    wanted: int
    kept: int
    inserted: int
    deleted: int
    embedded: int


async def load_rows(
    sm: async_sessionmaker[AsyncSession], act_id: str | None = None
) -> list[tuple[str, str, str, str, str, date, date | None]]:
    """`(act_id, section_id, heading, body, text_sha, valid_from, valid_to)` per interval."""
    query = (
        select(
            SectionInterval.act_id,
            SectionInterval.section_id,
            ActSection.heading,
            ActSection.body,
            SectionInterval.text_sha,
            SectionInterval.valid_from,
            SectionInterval.valid_to,
        )
        .join(
            ActSection,
            (ActSection.act_id == SectionInterval.act_id)
            & (ActSection.section_id == SectionInterval.section_id)
            & (ActSection.version_label == SectionInterval.first_ver),
        )
        .order_by(SectionInterval.act_id, SectionInterval.section_id, SectionInterval.valid_from)
    )
    if act_id is not None:
        query = query.where(SectionInterval.act_id == act_id)
    async with transaction(sm) as session:
        return [tuple(r) for r in (await session.execute(query)).all()]  # type: ignore[misc]  # Row → plain tuple


def plan(
    wanted: Sequence[Chunk], existing: dict[ChunkKey, tuple[str, date | None]]
) -> tuple[list[Chunk], list[ChunkKey]]:
    """(chunks to insert, keys to delete). A row is kept only if content and validity match.

    `existing` maps a chunk key to its stored `(content_sha, valid_to)`. Pure; unit-tested.
    """
    wanted_keys: dict[ChunkKey, Chunk] = {
        (c.act_id, c.section_id, c.valid_from, c.chunk_ix): c for c in wanted
    }
    to_insert: list[Chunk] = []
    to_delete: list[ChunkKey] = [k for k in existing if k not in wanted_keys]
    for key, chunk in wanted_keys.items():
        stored = existing.get(key)
        if stored == (chunk.content_sha, chunk.valid_to):
            continue
        if stored is not None:
            to_delete.append(key)  # changed: replace
        to_insert.append(chunk)
    return to_insert, sorted(to_delete)


async def refresh(
    sm: async_sessionmaker[AsyncSession],
    embedder: Embedder,
    *,
    act_id: str | None = None,
    max_tokens: int = 350,
) -> IndexReport:
    """Bring `legal_chunks` in line with `section_intervals` (all acts, or one)."""
    wanted = chunk_all(await load_rows(sm, act_id), max_tokens=max_tokens)
    async with transaction(sm) as session:
        query = select(
            LegalChunk.act_id,
            LegalChunk.section_id,
            LegalChunk.valid_from,
            LegalChunk.chunk_ix,
            LegalChunk.content_sha,
            LegalChunk.valid_to,
        )
        if act_id is not None:
            query = query.where(LegalChunk.act_id == act_id)
        existing = {(r[0], r[1], r[2], r[3]): (r[4], r[5]) for r in await session.execute(query)}
    to_insert, to_delete = plan(wanted, existing)

    # Embed each distinct text once, in a stable order.
    texts = sorted({c.content_sha: c.text for c in to_insert}.items())
    vectors = dict(
        zip((sha for sha, _ in texts), embedder.embed([t for _, t in texts]), strict=True)
    )

    async with transaction(sm) as session:
        for key in to_delete:
            await session.execute(
                delete(LegalChunk).where(
                    LegalChunk.act_id == key[0],
                    LegalChunk.section_id == key[1],
                    LegalChunk.valid_from == key[2],
                    LegalChunk.chunk_ix == key[3],
                )
            )
        for start in range(0, len(to_insert), INSERT_BATCH):
            session.add_all(
                LegalChunk(
                    act_id=c.act_id,
                    section_id=c.section_id,
                    text_sha=c.text_sha,
                    valid_from=c.valid_from,
                    valid_to=c.valid_to,
                    chunk_ix=c.chunk_ix,
                    heading=c.heading,
                    body=c.body,
                    content_sha=c.content_sha,
                    embedding=vectors[c.content_sha],
                )
                for c in to_insert[start : start + INSERT_BATCH]
            )
            await session.flush()
    report = IndexReport(
        wanted=len(wanted),
        kept=len(wanted) - len(to_insert),
        inserted=len(to_insert),
        deleted=len(to_delete),
        embedded=len(texts),
    )
    log.info("legal_chunks refreshed: %s", report)
    return report


__all__ = ["IndexReport", "load_rows", "plan", "refresh"]
