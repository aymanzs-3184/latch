"""Reciprocal rank fusion (retrieval.md "Search").

`score(d) = Σ_i 1 / (k + rank_i(d))`, ranks 1-based, summed over the rankings `d` appears in.
Ties are broken by the item itself (a section key sorts as `(act_id, section_id)`), so fusion
is deterministic: the same inputs always give the same order.
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence

DEFAULT_RRF_K = 60


def rrf[K: Hashable](
    rankings: Sequence[Sequence[K]], k: int = DEFAULT_RRF_K
) -> list[tuple[K, float]]:
    """Fuse best-first rankings into one best-first list of `(item, score)`.

    An item repeated within one ranking counts at its best rank only.
    """
    scores: dict[K, float] = {}
    for ranking in rankings:
        seen: set[K] = set()
        for rank, item in enumerate(ranking, start=1):
            if item in seen:
                continue
            seen.add(item)
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda pair: (-pair[1], _tiebreak(pair[0])))


def _tiebreak(item: object) -> str:
    return repr(item)


__all__ = ["DEFAULT_RRF_K", "rrf"]
