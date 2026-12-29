import itertools

import pytest

from latch.contracts import FieldName
from latch.extraction.confidence import agreement, final_confidence


@pytest.mark.parametrize(
    ("values", "want"),
    [
        (["a", "a", "a"], ("a", 1.0)),
        (["a", "a", "b"], ("a", 0.66)),
        (["a", "b", "a"], ("a", 0.66)),
        (["a", None, "a"], ("a", 0.66)),
        (["a", "b", "c"], (None, 0.0)),
        (["a", "b", None], (None, 0.0)),
        ([None, None, None], (None, 1.0)),  # unanimous "absent"
        ([None, None, "a"], (None, 0.66)),
        (["a"], ("a", 1.0)),
        (["a", "b"], (None, 0.0)),
        (["a", "a", "a", "b", "b"], ("a", 0.6)),
        ([], (None, 0.0)),
    ],
)
def test_agreement(values, want):
    assert agreement(values) == want


def test_agreement_every_n3_combination():
    for combo in itertools.product(["x", "y", None], repeat=3):
        value, score = agreement(combo)
        top = max(combo.count(v) for v in combo)
        assert score == {3: 1.0, 2: 0.66, 1: 0.0}[top]
        if top >= 2:
            assert combo.count(value) == top


@pytest.mark.parametrize(
    ("name", "agree", "found", "want"),
    [
        (FieldName.RENT_AMOUNT, 1.0, True, 1.0),
        (FieldName.RENT_AMOUNT, 1.0, False, 0.5),  # agreed but not printed → capped
        (FieldName.START_DATE, 0.66, False, 0.5),
        (FieldName.START_DATE, 0.4, False, 0.4),
        (FieldName.END_DATE, 1.0, None, 1.0),  # absent: check not applicable
        (FieldName.RENT_PERIOD, 1.0, False, 1.0),  # enum: never text-checked
    ],
)
def test_final_confidence(name, agree, found, want):
    assert final_confidence(name, agree, found, cap=0.5) == want
