"""L6 — resolving a citation to the section text in force on a date.

Two implementations of the `CitationResolver` port:

- `SqlCitationResolver` reads the `legal` tables.
- `FileCitationResolver` reads `data/sections_snapshot.jsonl`, so report tests and the
  evaluation harness need no database.

`on` is the rule's **anchor date**, supplied by the report. That is the whole point of the
temporal corpus: a 2019 lease is quoted the law as it stood in 2019, not today's text. If
the corpus does not reach back that far, the honest answer is `None` and the report says
the text is not available for that date — never today's wording presented as if it were
then.

A pending citation still resolves: the report decides how to label it.
"""

from __future__ import annotations

import json
import logging
from datetime import date
from pathlib import Path
from typing import ClassVar

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.contracts import Citation, SectionText
from latch.contracts.types import SectionId
from latch.legal.store import LegalStore

log = logging.getLogger(__name__)

CACHE_SIZE = 512


class SqlCitationResolver:
    """Resolves citations from the `legal` tables, with a small in-process cache."""

    IS_STUB: ClassVar[bool] = False

    def __init__(self, sm: async_sessionmaker[AsyncSession]) -> None:
        self._store = LegalStore(sm)
        self._cache: dict[tuple[str, str, date], SectionText | None] = {}

    async def resolve(self, citation: Citation, on: date) -> SectionText | None:
        """The cited section as it stood on `on`, or None if it cannot be resolved.

        None when the citation names no section, or when the corpus holds no text for that
        instrument on that date (not ingested, or the section did not exist yet).
        """
        if citation.section_id is None:
            return None
        key = (citation.act_id, str(citation.section_id), on)
        if key in self._cache:
            return self._cache[key]
        found = await self._store.section_at(citation.act_id, str(citation.section_id), on)
        result = None
        if found is not None:
            section, interval = found
            result = SectionText(
                act_id=section.act_id,
                section_id=SectionId(section.section_id),
                heading=section.heading,
                body=section.body,
                version_no=_numeric(section.version_label),
                valid_from=interval.valid_from,
                valid_to=interval.valid_to,
                text_sha=interval.text_sha,
            )
        if len(self._cache) >= CACHE_SIZE:
            self._cache.clear()
        self._cache[key] = result
        return result


class FileCitationResolver:
    """Same semantics from `sections_snapshot.jsonl` — no database needed."""

    IS_STUB: ClassVar[bool] = False

    def __init__(self, path: Path) -> None:
        self._rows: list[SectionText] = []
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self._rows.append(_from_snapshot(json.loads(line)))
        else:
            log.warning("no snapshot at %s; every citation will resolve to None", path)

    async def resolve(self, citation: Citation, on: date) -> SectionText | None:
        if citation.section_id is None:
            return None
        for row in self._rows:
            if (
                row.act_id == citation.act_id
                and row.section_id == citation.section_id
                and row.valid_from <= on
                and (row.valid_to is None or on < row.valid_to)
            ):
                return row
        return None


def _numeric(version_label: str) -> int:
    """The numeric part of a version label, for `SectionText.version_no` (typed int).

    A lettered version (079A) reports as its base number; the label itself is what the
    corpus keys on. See docs/DATA.md.
    """
    digits = "".join(c for c in version_label if c.isdigit())
    return int(digits) if digits else 0


def _from_snapshot(row: dict[str, object]) -> SectionText:
    valid_to = row.get("valid_to")
    return SectionText(
        act_id=str(row["act_id"]),
        section_id=SectionId(str(row["section_id"])),
        heading=str(row["heading"]),
        body=str(row["body"]),
        version_no=_numeric(str(row["version_label"])),
        valid_from=date.fromisoformat(str(row["valid_from"])),
        valid_to=date.fromisoformat(str(valid_to)) if valid_to else None,
        text_sha=str(row["text_sha"]),
    )


__all__ = ["FileCitationResolver", "SqlCitationResolver"]
