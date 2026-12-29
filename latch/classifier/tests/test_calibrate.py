"""Human review is mandatory, and calibration must never classify the test half."""

import pytest

from latch.classifier.calibrate import calibrate
from latch.classifier.compare_zero_shot import split
from latch.classifier.dataset import ClauseRecord
from latch.contracts import ClauseCategory, ClauseLabel, Risk


def _records() -> list[ClauseRecord]:
    return [
        ClauseRecord(
            id=f"h-{i}",
            text=f"Clause {i}",
            category=ClauseCategory.BOND,
            risk=Risk.REVIEW if i % 2 else Risk.OK,
            era="pre_2021",
            source="public",
            author="ES",
            human_verified=True,
        )
        for i in range(12)
    ]


class SpyClassifier:
    model_id = "test@pin"

    def __init__(self, records: list[ClauseRecord]) -> None:
        self.training_ids: list[str] = []
        self.rows = {r.id: r for r in records}
        self.seen: list[str] = []

    def classify(self, clauses):
        self.seen.extend(c.clause_id for c in clauses)
        return [
            ClauseLabel(
                clause_id=c.clause_id,
                category=ClauseCategory.BOND,
                risk=self.rows[c.clause_id].risk,
                risk_score=0.8 if self.rows[c.clause_id].risk is Risk.REVIEW else 0.1,
                category_scores={ClauseCategory.BOND: 1.0},
                model_id="test@pin",
            )
            for c in clauses
        ]


def test_calibration_keeps_test_half_unseen():
    rows = _records()
    spy = SpyClassifier(rows)
    evidence = calibrate(rows, spy)
    assert set(spy.seen) == {r.id for r in split(rows, "dev")}
    assert not set(spy.seen) & {r.id for r in split(rows, "test")}
    assert evidence["test_scored"] is False
    metrics = evidence["dev_metrics"]
    assert isinstance(metrics, dict) and metrics["false_flag_rate"] == 0


@pytest.mark.parametrize(
    "updates", [{"human_verified": False}, {"author": "claude"}, {"source": "synthetic"}]
)
def test_pending_or_synthetic_labels_cannot_calibrate(updates):
    rows = _records()
    rows[0] = rows[0].model_copy(update=updates)
    spy = SpyClassifier(rows)
    with pytest.raises(ValueError, match="human-checked"):
        calibrate(rows, spy)
    assert not spy.seen


def test_training_overlap_cannot_calibrate():
    rows = _records()
    spy = SpyClassifier(rows)
    spy.training_ids = [rows[0].id]
    with pytest.raises(ValueError, match="disjoint"):
        calibrate(rows, spy)
    assert not spy.seen
