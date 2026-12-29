"""ClauseLabel.concern (1.4.0): optional, review-only, a closed vocabulary."""

import pytest
from pydantic import ValidationError

from latch.contracts import ClauseCategory, ClauseLabel, ConcernCode, Risk


def _label(risk: Risk, concern: str | None) -> ClauseLabel:
    scores = {c: 1.0 if c is ClauseCategory.FEES else 0.0 for c in ClauseCategory}
    return ClauseLabel.model_validate(
        {
            "clause_id": "c0001",
            "category": "fees",
            "risk": risk,
            "category_scores": scores,
            "risk_score": 0.9,
            "model_id": "test",
            "concern": concern,
        }
    )


def test_a_review_label_can_name_its_concern():
    assert _label(Risk.REVIEW, "advance_rent").concern is ConcernCode.ADVANCE_RENT


def test_concern_defaults_to_none_so_older_labels_still_load():
    data = _label(Risk.REVIEW, None).model_dump(mode="json")
    del data["concern"]
    assert ClauseLabel.model_validate(data).concern is None


def test_an_ok_label_cannot_carry_a_concern():
    with pytest.raises(ValidationError, match="only given for a clause labelled review"):
        _label(Risk.OK, "advance_rent")


def test_a_concern_outside_the_list_is_rejected():
    with pytest.raises(ValidationError):
        _label(Risk.REVIEW, "landlord_is_mean")
