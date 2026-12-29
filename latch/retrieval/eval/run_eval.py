"""RT4 — retrieval evaluation: recall@k, MRR and the ablations (retrieval.md "Evaluation").

    python -m latch.retrieval.eval.run_eval [--check] [--out latch/retrieval/eval/results.json]

Runs every query in `queries.yaml` through each configuration below against the real index
(`python -m latch.retrieval index` first) with the real embedding model, and prints a markdown
table for `docs/phase-notes/retrieval.md`.

| config            | what it shows                                                       |
|-------------------|---------------------------------------------------------------------|
| lexical (BM25)    | true BM25 over the date-filtered chunks                             |
| lexical (FTS)     | Postgres `ts_rank_cd` — "Postgres full-text ranking", not BM25      |
| dense             | embeddings only                                                     |
| hybrid            | BM25 + dense, reciprocal rank fusion — the product configuration    |
| hybrid - expansion| without the landlord/tenant ↔ rental provider/renter expansion       |
| hybrid - temporal | without the date filter: shows the wrong-era hits the filter stops   |

A query is a hit at k when any of its `relevant` sections is among the top k. MRR uses the
first relevant hit within the top `k` (8), else 0. `wrong-era@8` is the share of returned
sections whose interval does not cover the query's date — 0 by construction whenever the
filter is on.

`--check` first confirms every relevant section exists in the database on its query's date
and stops if one does not: a query pointing at a section that was not law yet is a broken
query, not a retrieval miss.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from latch.config import get_settings
from latch.db.session import dispose_engines, make_sessionmaker
from latch.legal.store import LegalStore
from latch.retrieval.embed import SentenceTransformerEmbedder
from latch.retrieval.search import HybridRetriever

log = logging.getLogger(__name__)

HERE = Path(__file__).resolve().parent
QUERIES = HERE / "queries.yaml"
KS = (1, 5, 8)
TOP = max(KS)


@dataclass(frozen=True, slots=True)
class Query:
    id: str
    query: str
    on: date
    era: str
    legacy_vocab: bool
    relevant: frozenset[str]


@dataclass(frozen=True, slots=True)
class Outcome:
    """One query under one configuration."""

    query: Query
    returned: tuple[str, ...]  # section ids, best first
    wrong_era: int  # returned sections whose interval does not cover query.on


@dataclass(slots=True)
class Scores:
    n: int = 0
    hits: dict[int, int] = field(default_factory=lambda: dict.fromkeys(KS, 0))
    reciprocal: float = 0.0
    returned: int = 0
    wrong_era: int = 0

    def add(self, outcome: Outcome) -> None:
        self.n += 1
        rank = first_relevant(outcome.returned, outcome.query.relevant)
        for k in KS:
            self.hits[k] += rank is not None and rank <= k
        self.reciprocal += 1.0 / rank if rank is not None else 0.0
        self.returned += len(outcome.returned)
        self.wrong_era += outcome.wrong_era

    def row(self) -> dict[str, float]:
        if self.n == 0:
            return {}
        out = {f"recall@{k}": self.hits[k] / self.n for k in KS}
        out["mrr"] = self.reciprocal / self.n
        out["wrong_era@8"] = self.wrong_era / self.returned if self.returned else 0.0
        out["n"] = float(self.n)  # queries in this slice
        return out


def first_relevant(returned: Sequence[str], relevant: frozenset[str]) -> int | None:
    """1-based rank of the first relevant section in `returned`, or None."""
    for rank, section_id in enumerate(returned, start=1):
        if section_id in relevant:
            return rank
    return None


def load_queries(path: Path = QUERIES) -> list[Query]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [
        Query(
            id=q["id"],
            query=q["query"],
            on=q["date"],
            era=q["era"],
            legacy_vocab=bool(q["legacy_vocab"]),
            relevant=frozenset(str(s) for s in q["relevant"]),
        )
        for q in raw["queries"]
    ]


def breakdown(outcomes: Sequence[Outcome]) -> dict[str, dict[str, float]]:
    """Scores overall and by era / vocabulary, as `{slice: {metric: value}}`."""
    slices: dict[str, Scores] = {}
    for o in outcomes:
        vocab = "legacy words" if o.query.legacy_vocab else "current words"
        for name in ("all", o.query.era, vocab):
            slices.setdefault(name, Scores()).add(o)
    return {name: s.row() for name, s in slices.items()}


CONFIGS: dict[str, dict[str, Any]] = {
    "lexical (BM25)": {"use_dense": False, "lexical_mode": "bm25"},
    "lexical (FTS)": {"use_dense": False, "lexical_mode": "fts"},
    "dense": {"use_lexical": False},
    "hybrid": {},
    "hybrid - expansion": {"use_expansion": False},
    "hybrid - temporal": {"use_temporal_filter": False},
}


async def check(queries: Sequence[Query], act_id: str) -> list[str]:
    """Queries whose relevant section has no text in the database on the query's date."""
    store = LegalStore(make_sessionmaker(get_settings()))
    problems = []
    for q in queries:
        for section_id in sorted(q.relevant):
            if await store.section_at(act_id, section_id, q.on) is None:
                problems.append(f"{q.id}: s {section_id} not in force on {q.on}")
    return problems


async def run(queries: Sequence[Query], act_id: str) -> dict[str, dict[str, dict[str, float]]]:
    s = get_settings()
    r = s.retrieval
    sm = make_sessionmaker(s)
    embedder = SentenceTransformerEmbedder(
        r.embedding_model, dim=r.embedding_dim, device=r.device, batch_size=r.embed_batch_size
    )
    results: dict[str, dict[str, dict[str, float]]] = {}
    for name, kwargs in CONFIGS.items():
        retriever = HybridRetriever(
            sm, None if not kwargs.get("use_dense", True) else embedder, r, **kwargs
        )
        outcomes = []
        for q in queries:
            hits = await retriever.search(q.query, q.on, k=TOP)
            outcomes.append(
                Outcome(
                    query=q,
                    # A section of another instrument never counts (reg 31 is not s 31).
                    returned=tuple(
                        h.section.section_id
                        if h.section.act_id == act_id
                        else f"{h.section.act_id}:{h.section.section_id}"
                        for h in hits
                    ),
                    wrong_era=sum(
                        not (
                            h.section.valid_from <= q.on
                            and (h.section.valid_to is None or q.on < h.section.valid_to)
                        )
                        for h in hits
                    ),
                )
            )
        results[name] = breakdown(outcomes)
        log.info("%s: recall@8 %.3f", name, results[name]["all"]["recall@8"])
    return results


def markdown(results: dict[str, dict[str, dict[str, float]]], *, slice_: str = "all") -> str:
    """One table: a row per configuration, for one slice."""
    cols = [f"recall@{k}" for k in KS] + ["mrr", "wrong_era@8"]
    lines = [
        "| config | " + " | ".join(cols) + " |",
        "|---|" + "---|" * len(cols),
    ]
    for name, slices in results.items():
        row = slices.get(slice_, {})
        lines.append(f"| {name} | " + " | ".join(f"{row.get(c, 0.0):.3f}" for c in cols) + " |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m latch.retrieval.eval.run_eval")
    parser.add_argument("--check", action="store_true", help="validate the queries first")
    parser.add_argument("--out", type=Path, default=HERE / "results.json")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    queries = load_queries()

    async def go() -> int:
        try:
            act_id = yaml.safe_load(QUERIES.read_text(encoding="utf-8"))["act_id"]
            if args.check:
                problems = await check(queries, act_id)
                if problems:
                    sys.stdout.write("\n".join(problems) + "\n")
                    return 1
            results = await run(queries, act_id)
        finally:
            await dispose_engines()
        args.out.write_text(
            json.dumps(results, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
        for slice_ in ("all", "pre_2021", "post_2021", "legacy words", "current words"):
            n = int(next(iter(results.values())).get(slice_, {}).get("n", 0))
            sys.stdout.write(f"\n### {slice_} ({n} of {len(queries)} queries)\n\n")
            sys.stdout.write(markdown(results, slice_=slice_) + "\n")
        return 0

    return asyncio.run(go())


if __name__ == "__main__":
    sys.exit(main())
