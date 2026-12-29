"""L5 — reads and writes for the three `legal` tables.

One transaction per public method; no session crosses a folder boundary
(`docs/plans/db.md`). Everything here is derived data: `act_versions` and `act_sections`
come from `ingest`, `section_intervals` from `derive`, and both can be rebuilt from
`data/legal/raw` at any time. That is why the writes are wholesale replacements rather than
careful merges — there is no state worth preserving.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import date

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.db.models.legal import ActSection, ActVersion, SectionInterval
from latch.db.session import transaction
from latch.legal.diff import Interval
from latch.legal.extract_sections import SectionRecord
from latch.legal.versions import VersionMeta

log = logging.getLogger(__name__)


class LegalStore:
    """The `legal` partition. Construct with a sessionmaker; never hand one out."""

    def __init__(self, sm: async_sessionmaker[AsyncSession]) -> None:
        self._sm = sm

    # ---- writes -----------------------------------------------------------------

    async def upsert_versions(self, versions: Sequence[VersionMeta]) -> int:
        """Insert or update `act_versions`. Idempotent: re-running changes nothing."""
        if not versions:
            return 0
        rows = [
            {
                "act_id": v.act_id,
                "version_label": v.version_label,
                "version_no": v.version_no,
                "effective_from": v.effective_from,
                "effective_to": v.effective_to,
                "source_url": v.source_url,
                "document_url": v.document_url,
                "retrieved_at": v.retrieved_at,
                "sha256": v.sha256,
            }
            for v in versions
        ]
        statement = insert(ActVersion).values(rows)
        statement = statement.on_conflict_do_update(
            index_elements=["act_id", "version_label"],
            set_={
                c: statement.excluded[c]
                for c in (
                    "version_no",
                    "effective_from",
                    "effective_to",
                    "source_url",
                    "document_url",
                    "retrieved_at",
                    "sha256",
                )
            },
        )
        async with transaction(self._sm) as session:
            await session.execute(statement)
        return len(rows)

    async def replace_sections(
        self, act_id: str, version_label: str, sections: Sequence[SectionRecord]
    ) -> int:
        """Replace every section of one version, in one transaction.

        Duplicate section ids within a version are dropped with a warning, keeping the
        first. That is not hypothetical: two different 2013 Acts each inserted a section
        numbered 38I into the Interpretation of Legislation Act, and the consolidation
        carries both. Keeping the first is a placeholder — see docs/DATA.md.
        """
        seen: dict[str, SectionRecord] = {}
        for record in sections:
            if record.section_id in seen:
                log.warning(
                    "%s v%s: duplicate section %s in the source document; keeping the first",
                    act_id,
                    version_label,
                    record.section_id,
                )
                continue
            seen[record.section_id] = record
        async with transaction(self._sm) as session:
            await session.execute(
                delete(ActSection).where(
                    ActSection.act_id == act_id,
                    ActSection.version_label == version_label,
                )
            )
            if seen:
                await session.execute(
                    insert(ActSection).values(
                        [
                            {
                                "act_id": act_id,
                                "version_label": version_label,
                                "section_id": r.section_id,
                                "heading": r.heading,
                                "body": r.body,
                                "text_sha": r.text_sha,
                            }
                            for r in seen.values()
                        ]
                    )
                )
        return len(seen)

    async def replace_intervals(self, intervals: Sequence[Interval]) -> int:
        """TRUNCATE + INSERT `section_intervals` in one transaction (legal.md "Store").

        All-or-nothing on purpose: a half-rebuilt interval table would silently answer
        "what did s31 say on date D" with the wrong text.
        """
        async with transaction(self._sm) as session:
            await session.execute(delete(SectionInterval))
            if intervals:
                await session.execute(
                    insert(SectionInterval).values(
                        [
                            {
                                "act_id": i.act_id,
                                "section_id": i.section_id,
                                "valid_from": i.valid_from,
                                "valid_to": i.valid_to,
                                "text_sha": i.text_sha,
                                "first_ver": i.first_ver,
                                "last_ver": i.last_ver,
                            }
                            for i in intervals
                        ]
                    )
                )
        return len(intervals)

    # ---- reads ------------------------------------------------------------------

    async def versions(self, act_id: str | None = None) -> list[ActVersion]:
        """Every stored version, ordered by instrument then version number."""
        query = select(ActVersion).order_by(
            ActVersion.act_id, ActVersion.version_no, ActVersion.version_label
        )
        if act_id is not None:
            query = query.where(ActVersion.act_id == act_id)
        async with transaction(self._sm) as session:
            return list((await session.execute(query)).scalars())

    async def section_shas(self, act_id: str) -> dict[str, dict[str, str]]:
        """{version_label: {section_id: text_sha}} — the input `build_intervals` wants."""
        query = select(ActSection.version_label, ActSection.section_id, ActSection.text_sha).where(
            ActSection.act_id == act_id
        )
        out: dict[str, dict[str, str]] = {}
        async with transaction(self._sm) as session:
            for version_label, section_id, text_sha in await session.execute(query):
                out.setdefault(version_label, {})[section_id] = text_sha
        return out

    async def section_at(
        self, act_id: str, section_id: str, on: date
    ) -> tuple[ActSection, SectionInterval] | None:
        """The section text in force on `on`, with the interval that selected it.

        The join is the query in docs/plans/legal.md "Citations": find the interval
        covering the date, then take the section row from the version where that wording
        first appeared.
        """
        query = (
            select(ActSection, SectionInterval)
            .join(
                SectionInterval,
                (SectionInterval.act_id == ActSection.act_id)
                & (SectionInterval.section_id == ActSection.section_id)
                & (SectionInterval.first_ver == ActSection.version_label),
            )
            .where(
                SectionInterval.act_id == act_id,
                SectionInterval.section_id == section_id,
                SectionInterval.valid_from <= on,
                (SectionInterval.valid_to.is_(None)) | (SectionInterval.valid_to > on),
            )
        )
        async with transaction(self._sm) as session:
            row = (await session.execute(query)).first()
        if row is None:
            return None
        return row[0], row[1]

    async def intervals(self, act_id: str | None = None) -> list[SectionInterval]:
        query = select(SectionInterval).order_by(
            SectionInterval.act_id, SectionInterval.section_id, SectionInterval.valid_from
        )
        if act_id is not None:
            query = query.where(SectionInterval.act_id == act_id)
        async with transaction(self._sm) as session:
            return list((await session.execute(query)).scalars())

    async def changed_at(self, act_id: str, on: date) -> list[str]:
        """Section ids whose wording changed exactly at `on`."""
        query = (
            select(SectionInterval.section_id)
            .where(SectionInterval.act_id == act_id, SectionInterval.valid_from == on)
            .order_by(SectionInterval.section_id)
        )
        async with transaction(self._sm) as session:
            return list((await session.execute(query)).scalars())

    async def counts(self) -> dict[str, int]:
        """Row counts per table, for the CLI to report."""
        async with transaction(self._sm) as session:
            return {
                "act_versions": (
                    await session.execute(select(func.count()).select_from(ActVersion))
                ).scalar_one(),
                "act_sections": (
                    await session.execute(select(func.count()).select_from(ActSection))
                ).scalar_one(),
                "section_intervals": (
                    await session.execute(select(func.count()).select_from(SectionInterval))
                ).scalar_one(),
            }


__all__ = ["LegalStore"]
