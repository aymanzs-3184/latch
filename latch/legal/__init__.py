"""Temporal corpus of the Residential Tenancies Act 1997 (Vic). See docs/plans/legal.md.

Factories are frozen (name + signature). Replace what they return, never rename them.
"""

from pathlib import Path

from latch.config import Settings
from latch.contracts.ports import CitationResolver
from latch.db.session import make_sessionmaker
from latch.legal.citations import FileCitationResolver, SqlCitationResolver

SNAPSHOT = Path(__file__).parent / "data" / "sections_snapshot.jsonl"


def build_citation_resolver(s: Settings) -> CitationResolver:
    """The resolver the report quotes section text through.

    Backed by the `legal` tables by default. `LATCH_LEGAL__USE_SNAPSHOT=1` switches to the
    committed `sections_snapshot.jsonl`, which answers the same questions for the sections
    the rules actually cite — that is what lets the report tests and the evaluation harness
    run with no database.
    """
    if s.legal.use_snapshot:
        return FileCitationResolver(SNAPSHOT)
    return SqlCitationResolver(make_sessionmaker(s))


__all__ = ["build_citation_resolver"]
