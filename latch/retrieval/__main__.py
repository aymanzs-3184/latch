"""Retrieval CLI (retrieval.md RT1/RT3).

    python -m latch.retrieval index  [--act rta1997vic | --all]
    python -m latch.retrieval search "can my landlord keep the bond" --on 2024-03-01 [-k 8]

`index` builds or refreshes `legal_chunks` from `section_intervals` (run `python -m latch.legal
ingest` and `derive` first) for **the Act** (`settings.legal.act_id`) unless given `--act` or
`--all`: retrieval.md is search over the Act, and the regulations' numbers would collide with
its own. It is incremental, so re-running after a new Act version embeds only what changed.
`search` runs the real `HybridRetriever` and prints section ids and ranks, for checking by hand.
Both need Postgres; `index` and the first `search` load the embedding model (on the GPU when
there is one).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from datetime import date

from latch.config import get_settings
from latch.db.session import dispose_engines, make_sessionmaker
from latch.retrieval.embed import SentenceTransformerEmbedder
from latch.retrieval.index import refresh
from latch.retrieval.search import HybridRetriever

log = logging.getLogger(__name__)


async def cmd_index(args: argparse.Namespace) -> int:
    s = get_settings()
    r = s.retrieval
    embedder = SentenceTransformerEmbedder(
        r.embedding_model, dim=r.embedding_dim, device=r.device, batch_size=r.embed_batch_size
    )
    act_id = None if args.all else (args.act or s.legal.act_id)
    report = await refresh(
        make_sessionmaker(s), embedder, act_id=act_id, max_tokens=r.chunk_max_tokens
    )
    log.info(
        "%d chunks wanted: %d kept, %d inserted, %d deleted (%d texts embedded on %s)",
        report.wanted,
        report.kept,
        report.inserted,
        report.deleted,
        report.embedded,
        embedder.device,
    )
    return 0


async def cmd_search(args: argparse.Namespace) -> int:
    s = get_settings()
    r = s.retrieval
    embedder = SentenceTransformerEmbedder(
        r.embedding_model, dim=r.embedding_dim, device=r.device, batch_size=r.embed_batch_size
    )
    retriever = HybridRetriever(make_sessionmaker(s), embedder, r)
    hits = await retriever.search(args.query, date.fromisoformat(args.on), k=args.k)
    for n, hit in enumerate(hits, start=1):
        sys.stdout.write(
            f"{n:2d}. {hit.section.act_id} s {hit.section.section_id:<6} "
            f"score {hit.score:.4f}  lexical {hit.lexical_rank}  dense {hit.dense_rank}  "
            f"[{hit.section.valid_from} .. {hit.section.valid_to or 'now'}]  "
            f"{hit.section.heading}\n"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m latch.retrieval")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("index", help="build/refresh legal_chunks (embeds what changed)")
    p.add_argument("--act", default=None, help="instrument id (default: settings.legal.act_id)")
    p.add_argument("--all", action="store_true", help="every instrument in section_intervals")
    p.set_defaults(func=cmd_index)

    p = sub.add_parser("search", help="run a hybrid search and print the hits")
    p.add_argument("query")
    p.add_argument("--on", required=True, help="the date the law is read at (YYYY-MM-DD)")
    p.add_argument("-k", type=int, default=8)
    p.set_defaults(func=cmd_search)

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s %(message)s",
    )

    async def run() -> int:
        try:
            result: int = await args.func(args)
            return result
        finally:
            await dispose_engines()

    return asyncio.run(run())


if __name__ == "__main__":
    sys.exit(main())
