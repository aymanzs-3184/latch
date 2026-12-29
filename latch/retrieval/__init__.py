"""Hybrid search over the legal corpus (Phase 2). See docs/plans/retrieval.md.

Factories are frozen (name + signature). Replace what they return, never rename them.

`build_retriever` returns the real `HybridRetriever` when `settings.retrieval.enabled`, and
the finds-nothing stub otherwise. Retrieval is off by default because it is not in the MVP:
the architecture ships it only together with a verification layer (retrieval.md, RT5). Its
wiring into `Deps` is not done here.
"""

from datetime import date
from typing import ClassVar

from latch.config import Settings
from latch.contracts import RetrievalHit
from latch.contracts.ports import Retriever


class StubRetriever:
    """Phase 0 stub: finds nothing. Still what `build_retriever` gives when retrieval is off."""

    IS_STUB: ClassVar[bool] = True

    async def search(self, query: str, on: date, k: int = 8) -> list[RetrievalHit]:
        return []


def build_retriever(s: Settings) -> Retriever:
    """The `Retriever` port: hybrid search when `s.retrieval.enabled`, else the stub.

    Builds no model and opens no connection: the embedder loads on the first search.
    """
    if not s.retrieval.enabled:
        return StubRetriever()
    # Imported here so that `import latch.retrieval` stays light (no SQLAlchemy models,
    # no pgvector) for processes that never search.
    from latch.db.session import make_sessionmaker  # noqa: PLC0415
    from latch.retrieval.embed import LazyEmbedder  # noqa: PLC0415
    from latch.retrieval.search import HybridRetriever  # noqa: PLC0415

    r = s.retrieval
    embedder = LazyEmbedder(
        r.embedding_model, dim=r.embedding_dim, device=r.device, batch_size=r.embed_batch_size
    )
    return HybridRetriever(make_sessionmaker(s), embedder, r)


__all__ = ["StubRetriever", "build_retriever"]
