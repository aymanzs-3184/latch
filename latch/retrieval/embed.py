"""Sentence embeddings for dense retrieval (retrieval.md "Files": embed.py).

`Embedder` is the protocol the rest of the package uses; `SentenceTransformerEmbedder` is the
real one (`all-MiniLM-L6-v2`, 384 dimensions). Vectors are **L2-normalised**, so the cosine
distance pgvector computes (`<=>`) is `1 - dot product`.

The device is chosen once: `"auto"` takes the GPU when torch can use it (the MX230 on the
development laptop, see `docs/notes/gpu-setup.md`) and the CPU
otherwise. Both give the same vectors to ~1e-7, so an index built on one machine is searched
correctly from the other. A CUDA out-of-memory error halves the batch and retries rather than
failing an indexing run.

`sentence-transformers` (and torch) are imported lazily inside the class: importing
`latch.retrieval` never loads a model, and the API process does not need torch.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable

log = logging.getLogger(__name__)

MIN_BATCH = 1


@runtime_checkable
class Embedder(Protocol):
    """Text → unit-length vectors of length `dim`, in input order."""

    dim: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class SentenceTransformerEmbedder:
    """`sentence-transformers` on the CPU or a CUDA GPU, batched, normalised."""

    def __init__(
        self, model_name: str, *, dim: int, device: str = "auto", batch_size: int = 64
    ) -> None:
        # Optional dependency (pyproject `retrieval` group); the ignore covers venvs without it.
        import torch  # type: ignore[import-not-found, unused-ignore]  # noqa: PLC0415
        from sentence_transformers import (  # type: ignore[import-not-found, unused-ignore]  # noqa: PLC0415
            SentenceTransformer,
        )

        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        self.device = device
        self.dim = dim
        self.batch_size = batch_size
        self._torch: Any = torch
        self._model: Any = SentenceTransformer(model_name, device=device)
        # Renamed in sentence-transformers 6 (get_sentence_embedding_dimension is deprecated).
        dimension = getattr(self._model, "get_embedding_dimension", None)
        got = dimension() if dimension else self._model.get_sentence_embedding_dimension()
        if got != dim:
            raise ValueError(f"{model_name} gives {got}-dimensional vectors, settings say {dim}")
        log.info("embedder %s on %s (batch %d)", model_name, device, batch_size)

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed `texts` in order. Retries with a smaller batch on CUDA out-of-memory."""
        if not texts:
            return []
        batch = self.batch_size
        while True:
            try:
                vectors = self._model.encode(
                    list(texts),
                    batch_size=batch,
                    normalize_embeddings=True,
                    convert_to_numpy=True,
                    show_progress_bar=False,
                )
                return [[float(x) for x in row] for row in vectors]
            except self._torch.cuda.OutOfMemoryError:
                if batch <= MIN_BATCH:
                    raise
                batch = max(MIN_BATCH, batch // 2)
                self._torch.cuda.empty_cache()
                log.warning("CUDA out of memory; retrying with batch %d", batch)


class LazyEmbedder:
    """Builds the real embedder on first use, so constructing a retriever loads no model.

    `build_retriever` runs at process start-up; loading torch and the model there would cost
    seconds and hundreds of MB in every process that merely might search.
    """

    def __init__(
        self, model_name: str, *, dim: int, device: str = "auto", batch_size: int = 64
    ) -> None:
        self.dim = dim
        self._args = (model_name, dim, device, batch_size)
        self._real: SentenceTransformerEmbedder | None = None

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if self._real is None:
            model_name, dim, device, batch_size = self._args
            self._real = SentenceTransformerEmbedder(
                model_name, dim=dim, device=device, batch_size=batch_size
            )
        return self._real.embed(texts)


__all__ = ["Embedder", "LazyEmbedder", "SentenceTransformerEmbedder"]
