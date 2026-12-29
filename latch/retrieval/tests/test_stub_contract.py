"""Integration guarantee for the retrieval port. Keep passing with the real implementation."""

from datetime import date

from latch import retrieval
from latch.config import Settings
from latch.contracts import RetrievalHit
from latch.contracts.ports import Retriever


async def test_retriever():
    r = retrieval.build_retriever(Settings())
    assert isinstance(r, Retriever)
    hits = await r.search("bond maximum", date(2024, 3, 1), k=3)
    assert len(hits) <= 3
    assert all(isinstance(h, RetrievalHit) for h in hits)
