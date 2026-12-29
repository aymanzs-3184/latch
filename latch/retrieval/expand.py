"""Query expansion across the 2021 vocabulary change (retrieval.md "Search").

The Act said "landlord" and "tenant" until 29 March 2021 and "residential rental provider"
and "renter" after. A renter asking about a 2019 lease in today's words would otherwise miss
the text in force then. `latch.legal.eras.expand_terms` owns the vocabulary; this module only
turns a query into the terms to search for.
"""

from __future__ import annotations

from latch.legal.eras import expand_terms


def expand(query: str) -> str:
    """`query` followed by every era variant of the party terms it uses, not already in it.

    `"can my landlord keep the bond"` → `"can my landlord keep the bond rental provider"`;
    `"… the renter …"` gains `"tenant"` (order: the query, then the variants sorted). A query
    with no party terms comes back unchanged.
    """
    lowered = query.lower()
    extra = sorted(term for term in expand_terms(query) if term not in lowered)
    return " ".join([query, *extra]) if extra else query


__all__ = ["expand"]
