"""Hybrid retrieval settings (Phase 2). Owner: retrieval."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


class RetrievalSettings(BaseModel):
    model_config = ConfigDict(frozen=True)
    enabled: bool = False
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dim: int = 384
    # "auto" = the GPU when torch can use one, else the CPU. Both give the same vectors to
    # ~1e-7 (docs/notes/gpu_check.py); the GPU only makes indexing faster.
    device: Literal["auto", "cpu", "cuda"] = "auto"
    embed_batch_size: int = 64  # halved automatically on a CUDA out-of-memory error
    # Chunks: one per section up to this many (approximate) tokens, else split on subsections.
    chunk_max_tokens: int = 350
    # "bm25": true BM25 (rank_bm25) over the date-filtered candidates; "fts": Postgres
    # ts_rank_cd, which is NOT BM25. retrieval.md asks for both, compared in the eval.
    lexical_mode: Literal["bm25", "fts"] = "bm25"
    candidates: int = 50  # per ranker, before fusion
    k: int = 8
    rrf_k: int = 60
