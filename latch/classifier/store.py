"""SqlClauseStore — persists clauses and labels (partition `clauses`). Real from Phase 0."""

from collections.abc import Sequence
from typing import ClassVar
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.contracts import BBox, Clause, ClauseId, ClauseLabel
from latch.db.models import ClauseLabelRow, ClauseRow
from latch.db.session import transaction


class SqlClauseStore:
    """Implements ports.ClauseStore. save() is an idempotent upsert."""

    IS_STUB: ClassVar[bool] = False

    def __init__(self, sm: async_sessionmaker[AsyncSession]) -> None:
        self._sm = sm

    async def save(
        self, document_id: UUID, clauses: Sequence[Clause], labels: Sequence[ClauseLabel]
    ) -> None:
        async with transaction(self._sm) as s:
            if clauses:
                cstmt = insert(ClauseRow).values(
                    [
                        {
                            "document_id": document_id,
                            "clause_id": c.clause_id,
                            "ordinal": c.ordinal,
                            "text_redacted": c.text,
                            "page": c.page,
                            "bbox": None if c.bbox is None else c.bbox.model_dump(mode="json"),
                            "item_ref": c.item_ref,
                            "section": c.section,
                        }
                        for c in clauses
                    ]
                )
                cols = ("ordinal", "text_redacted", "page", "bbox", "item_ref", "section")
                await s.execute(
                    cstmt.on_conflict_do_update(
                        index_elements=[ClauseRow.document_id, ClauseRow.clause_id],
                        set_={k: cstmt.excluded[k] for k in cols},
                    )
                )
            if labels:
                lstmt = insert(ClauseLabelRow).values(
                    [
                        {
                            "document_id": document_id,
                            "clause_id": lb.clause_id,
                            "model_id": lb.model_id,
                            "category": lb.category,
                            "risk": lb.risk,
                            "category_scores": {k.value: v for k, v in lb.category_scores.items()},
                            "risk_score": lb.risk_score,
                            "concern": None if lb.concern is None else lb.concern.value,
                        }
                        for lb in labels
                    ]
                )
                label_cols = ("category", "risk", "category_scores", "risk_score", "concern")
                await s.execute(
                    lstmt.on_conflict_do_update(
                        index_elements=[
                            ClauseLabelRow.document_id,
                            ClauseLabelRow.clause_id,
                            ClauseLabelRow.model_id,
                        ],
                        set_={k: lstmt.excluded[k] for k in label_cols},
                    )
                )

    async def load(self, document_id: UUID) -> tuple[list[Clause], list[ClauseLabel]]:
        async with transaction(self._sm) as s:
            crows = (
                await s.execute(
                    select(ClauseRow)
                    .where(ClauseRow.document_id == document_id)
                    .order_by(ClauseRow.ordinal)
                )
            ).scalars()
            clauses = [
                Clause(
                    clause_id=ClauseId(r.clause_id),
                    document_id=r.document_id,
                    ordinal=r.ordinal,
                    text=r.text_redacted,
                    page=r.page,
                    bbox=None if r.bbox is None else BBox.model_validate(r.bbox),
                    item_ref=r.item_ref,
                    section=r.section,
                )
                for r in crows
            ]
            lrows = (
                await s.execute(
                    select(ClauseLabelRow)
                    .where(ClauseLabelRow.document_id == document_id)
                    .order_by(ClauseLabelRow.clause_id, ClauseLabelRow.model_id)
                )
            ).scalars()
            labels = [
                ClauseLabel(
                    clause_id=ClauseId(r.clause_id),
                    category=r.category,
                    risk=r.risk,
                    category_scores=r.category_scores,
                    risk_score=r.risk_score,
                    model_id=r.model_id,
                    concern=r.concern,
                )
                for r in lrows
            ]
        return clauses, labels
