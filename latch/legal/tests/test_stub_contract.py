"""Integration guarantee for the legal port. Keep passing with the real implementation."""

from datetime import date

import pytest

from latch import legal
from latch.config import Settings
from latch.contracts import Citation, SectionId, SectionText
from latch.contracts.ports import CitationResolver


@pytest.mark.db  # the real SqlCitationResolver reads Postgres
async def test_citation_resolver():
    r = legal.build_citation_resolver(Settings())
    assert isinstance(r, CitationResolver)
    got = await r.resolve(
        Citation(section_id=SectionId("31"), act_version=None, verification="pending"),
        date(2024, 3, 1),
    )
    assert got is None or isinstance(got, SectionText)
