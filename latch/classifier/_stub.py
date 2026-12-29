"""Phase 0 stub classifier: every clause `other` / `ok`."""

from collections.abc import Sequence
from typing import ClassVar

from latch.contracts import Clause, ClauseCategory, ClauseLabel, Risk


class StubClassifier:
    IS_STUB: ClassVar[bool] = True
    model_id: str = "stub-classifier"

    def classify(self, clauses: Sequence[Clause]) -> list[ClauseLabel]:
        scores = {c: (1.0 if c is ClauseCategory.OTHER else 0.0) for c in ClauseCategory}
        return [
            ClauseLabel(
                clause_id=c.clause_id,
                category=ClauseCategory.OTHER,
                risk=Risk.OK,
                category_scores=scores,
                risk_score=0.0,
                model_id=self.model_id,
            )
            for c in clauses
        ]
