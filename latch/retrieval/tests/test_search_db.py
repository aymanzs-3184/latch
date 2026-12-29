"""RT1/RT3 — index + HybridRetriever against Postgres (marked `db`; port 5433).

The embedder here is a deterministic bag-of-words hash, not the real model: these tests are
about the SQL (the temporal filter, hydration, incremental refresh), not about embedding
quality, which the evaluation (`eval/run_eval.py`) measures with the real model.

`legal_chunks` is emptied at the start of each test. `latch.testing.db.clean_db` leaves the
legal partition alone on purpose (the corpus is expensive), and search is not scoped by
instrument, so a chunk left by another test would otherwise be a candidate here. This runs in
the TEST database only.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.config.retrieval import RetrievalSettings
from latch.contracts import Citation
from latch.contracts.types import SectionId
from latch.legal.citations import SqlCitationResolver
from latch.legal.diff import build_intervals
from latch.legal.extract_sections import SectionRecord
from latch.legal.store import LegalStore
from latch.legal.versions import VersionMeta, close_intervals
from latch.retrieval import index
from latch.retrieval.lexical import tokenize
from latch.retrieval.search import HybridRetriever

pytestmark = pytest.mark.db

DIM = 384
V098, V111 = date(2021, 3, 29), date(2025, 11, 25)


class HashEmbedder:
    """Bag of words hashed into 384 buckets, L2-normalised. Deterministic, model-free."""

    dim = DIM

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out = []
        for t in texts:
            v = [0.0] * DIM
            for tok in tokenize(t):
                v[int(hashlib.sha256(tok.encode()).hexdigest(), 16) % DIM] += 1.0
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / norm for x in v])
        return out


def version(act: str, label: str, frm: date) -> VersionMeta:
    return VersionMeta(
        act_id=act,
        version_label=label,
        effective_from=frm,
        effective_to=None,
        source_url=f"https://example.invalid/{label}",
        document_url=f"https://example.invalid/{label}.docx",
        sha256="0" * 64,
        retrieved_at=datetime(2026, 10, 5, tzinfo=UTC),
        filename=f"{act}/v{label}.docx",
    )


BOND = SectionRecord(
    "31", "What is the maximum bond?", "(1) A bond must not exceed one month's rent."
)
PETS = SectionRecord("71A", "Pets", "(1) A renter may keep a pet with consent.")
RENT_60 = SectionRecord(
    "44", "Rent increases", "(1) The renter must be given at least 60 days notice of an increase."
)
RENT_90 = SectionRecord(
    "44", "Rent increases", "(1) The renter must be given at least 90 days notice of an increase."
)


@pytest.fixture
def act(request: pytest.FixtureRequest) -> str:
    return f"rt-{request.node.name[:40]}"


@pytest.fixture
async def corpus(sm: async_sessionmaker[AsyncSession], act: str) -> str:
    """Two versions of a tiny Act: s 44 changes from 60 to 90 days; s 31 and s 71A do not."""
    async with sm() as session, session.begin():
        await session.execute(text("DELETE FROM legal_chunks"))
    store = LegalStore(sm)
    versions = close_intervals([version(act, "098", V098), version(act, "111", V111)])
    await store.upsert_versions(versions)
    await store.replace_sections(act, "098", [BOND, RENT_60, PETS])
    await store.replace_sections(act, "111", [BOND, RENT_90, PETS])
    await store.replace_intervals(build_intervals(versions, await store.section_shas(act)))
    await index.refresh(sm, HashEmbedder(), act_id=act)
    return act


def retriever(sm: async_sessionmaker[AsyncSession], **kw: object) -> HybridRetriever:
    return HybridRetriever(sm, HashEmbedder(), RetrievalSettings(), **kw)  # type: ignore[arg-type]  # test-only kwargs


async def test_the_index_has_one_chunk_set_per_interval(
    sm: async_sessionmaker[AsyncSession], corpus: str
) -> None:
    async with sm() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT section_id, valid_from, valid_to FROM legal_chunks "
                    "WHERE act_id = :a ORDER BY section_id, valid_from"
                ),
                {"a": corpus},
            )
        ).all()
    assert [(r[0], r[1], r[2]) for r in rows] == [
        ("31", V098, None),
        ("44", V098, V111),
        ("44", V111, None),
        ("71A", V098, None),
    ]


async def test_a_second_refresh_changes_nothing(
    sm: async_sessionmaker[AsyncSession], corpus: str
) -> None:
    report = await index.refresh(sm, HashEmbedder(), act_id=corpus)
    assert (report.inserted, report.deleted, report.embedded) == (0, 0, 0)
    assert report.kept == report.wanted == 4


@pytest.mark.parametrize("mode", ["bm25", "fts"])
@pytest.mark.parametrize(
    ("on", "expected"), [(date(2024, 3, 1), "60 days"), (date(2026, 1, 1), "90 days")]
)
async def test_the_temporal_filter_returns_only_the_text_in_force(
    sm: async_sessionmaker[AsyncSession], corpus: str, mode: str, on: date, expected: str
) -> None:
    """The core property: a 2024 question never sees the 2025 amendment, and vice versa."""
    hits = await retriever(sm, lexical_mode=mode).search("notice of a rent increase", on, k=3)
    rent = [h for h in hits if h.section.section_id == "44"]
    assert len(rent) == 1
    assert expected in rent[0].section.body
    assert rent[0].section.valid_from <= on
    assert rent[0].section.valid_to is None or on < rent[0].section.valid_to


async def test_without_the_filter_both_eras_come_back(
    sm: async_sessionmaker[AsyncSession], corpus: str
) -> None:
    """The ablation the eval reports: switch the filter off and the wrong-era text appears."""
    hits = await retriever(sm, use_temporal_filter=False).search(
        "notice of a rent increase", date(2024, 3, 1), k=4
    )
    bodies = [h.section.body for h in hits if h.section.section_id == "44"]
    assert any("60 days" in b for b in bodies) and any("90 days" in b for b in bodies)


async def test_hits_carry_both_ranks_and_match_the_citation_resolver(
    sm: async_sessionmaker[AsyncSession], corpus: str
) -> None:
    """A hit's SectionText is exactly what `SqlCitationResolver` gives for that section."""
    on = date(2024, 3, 1)
    [top, *_] = await retriever(sm).search("maximum bond one month", on, k=3)
    assert top.section.section_id == "31"
    assert top.lexical_rank == 1 and top.dense_rank == 1
    resolved = await SqlCitationResolver(sm).resolve(
        Citation.model_validate(
            {"act_id": corpus, "section_id": SectionId("31"), "act_version": None}
            | (
                {"verification": "pending"}
                if "verification" in Citation.model_fields
                else {"pending_review": True}
            )
        ),
        on,
    )
    assert top.section == resolved


async def test_a_named_section_is_found_even_without_shared_words(
    sm: async_sessionmaker[AsyncSession], corpus: str
) -> None:
    hits = await retriever(sm, use_dense=False).search("what does s 71A say", date(2024, 3, 1))
    assert hits[0].section.section_id == "71A"


async def test_k_limits_the_number_of_sections(
    sm: async_sessionmaker[AsyncSession], corpus: str
) -> None:
    hits = await retriever(sm).search("renter rent bond pet notice", date(2024, 3, 1), k=2)
    assert len(hits) == 2
    assert len({h.section.section_id for h in hits}) == 2
