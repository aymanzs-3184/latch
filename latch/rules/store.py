"""SqlDeterminationStore — the DB writer for determinations. Real from Phase 0.

Deliberately outside the `engine-is-pure` import contract: the engine never imports this.
"""

from typing import ClassVar
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.contracts import Determination
from latch.db.models import DeterminationRow, FlagRow, RuleResultRow
from latch.db.session import transaction


class SqlDeterminationStore:
    """Implements ports.DeterminationStore. save() is idempotent per job_id."""

    IS_STUB: ClassVar[bool] = False

    def __init__(self, sm: async_sessionmaker[AsyncSession]) -> None:
        self._sm = sm

    async def save(self, job_id: UUID, d: Determination) -> UUID:
        """Insert the determination for this job; returns the existing id if already saved."""
        async with transaction(self._sm) as s:
            stmt = (
                insert(DeterminationRow)
                .values(
                    id=uuid4(),
                    job_id=job_id,
                    document_id=d.document_id,
                    mode=d.mode,
                    rule_pack_sha=d.rule_pack_sha,
                    engine_version=d.engine_version,
                    contract_version=d.contract_version,
                    payload=d.model_dump(mode="json"),
                )
                .on_conflict_do_nothing(index_elements=[DeterminationRow.job_id])
                .returning(DeterminationRow.id)
            )
            new_id = (await s.execute(stmt)).scalar_one_or_none()
            if new_id is None:
                existing = await s.execute(
                    select(DeterminationRow.id).where(DeterminationRow.job_id == job_id)
                )
                return existing.scalar_one()
            for r in d.results:
                s.add(
                    RuleResultRow(
                        determination_id=new_id,
                        rule_id=r.rule_id,
                        rule_version=r.rule_version,
                        enabled=r.enabled,
                        outcome=r.outcome,
                        reason_code=r.reason_code,
                        anchor_date=r.anchor_date,
                    )
                )
            for f in d.flags:
                s.add(
                    FlagRow(
                        determination_id=new_id,
                        flag_id=f.flag_id,
                        origin=f.origin,
                        outcome=f.outcome,
                        severity=f.severity.value,
                        rule_id=f.rule_id,
                        clause_id=f.clause_id,
                    )
                )
            return new_id

    async def load(self, determination_id: UUID) -> Determination | None:
        async with transaction(self._sm) as s:
            row = await s.get(DeterminationRow, determination_id)
            return None if row is None else Determination.model_validate(row.payload)
