"""Hand-computed metric checks; these are not performance measurements."""

import math

import pytest

from latch.classifier.metrics import (
    bootstrap_ci,
    category_report,
    cohen_kappa,
    paired_bootstrap_delta,
    risk_report,
)
from latch.classifier.threshold import choose_threshold
from latch.contracts import ClauseCategory as C
from latch.contracts import Risk as R


def accuracy(gold, predicted):
    return sum(a == b for a, b in zip(gold, predicted, strict=True)) / len(gold)


def test_macro_f1_includes_all_seven_categories():
    result = category_report([C.BOND, C.BOND, C.FEES], [C.BOND, C.FEES, C.FEES])
    assert result["macro_f1"] == pytest.approx((2 / 3 + 2 / 3) / 7)
    assert result["per_label"]["bond"]["precision"] == 1
    assert result["per_label"]["bond"]["recall"] == 0.5
    assert result["per_label"]["fees"]["support"] == 1


def test_risk_metrics_and_average_precision_with_ties():
    result = risk_report([R.OK, R.REVIEW, R.OK, R.REVIEW], [0.1, 0.9, 0.8, 0.7], 0.8)
    assert result["precision"] == result["recall"] == result["false_flag_rate"] == 0.5
    assert result["auprc"] == pytest.approx((1 + 2 / 3) / 2)
    tied = risk_report([R.OK, R.REVIEW, R.OK, R.REVIEW], [0.5] * 4, 0.5)
    assert tied["auprc"] == 0.5


def test_unsupported_class_is_missing_instead_of_fake_zero():
    assert risk_report([R.REVIEW], [0.9], 0.8)["false_flag_rate"] is None
    assert risk_report([R.OK], [0.1], 0.8)["auprc"] is None


def test_threshold_selects_lowest_feasible_value_on_validation():
    assert choose_threshold([R.OK, R.OK, R.REVIEW, R.REVIEW], [0.1, 0.5, 0.9, 0.7], 0) == 0.7
    assert choose_threshold([R.OK, R.REVIEW], [0.1, 0.9], 1) == 0
    with pytest.raises(ValueError, match="both"):
        choose_threshold([R.OK], [0.1])
    with pytest.raises(ValueError, match="no threshold"):
        choose_threshold([R.OK, R.REVIEW], [1, 0.9], 0)


def test_bad_scores_cannot_produce_metrics():
    for scores in [[float("nan")], [float("inf")], [-0.1], [1.1], []]:
        with pytest.raises(ValueError):
            risk_report([R.OK], scores, 0.5)
    with pytest.raises(ValueError):
        category_report([C.BOND], [])


def test_cohen_agreement_requires_independent_pair_vectors():
    assert cohen_kappa([R.OK, R.OK, R.REVIEW, R.REVIEW], [R.OK, R.REVIEW, R.OK, R.REVIEW]) == 0
    assert cohen_kappa([R.OK, R.REVIEW], [R.OK, R.REVIEW]) == 1
    assert cohen_kappa([R.OK], [R.OK]) is None
    with pytest.raises(ValueError):
        cohen_kappa([], [])


def test_bootstrap_is_reproducible_and_paired_identical_models_have_zero_delta():
    y, predictions = [0, 1, 0, 1], [0, 1, 1, 1]
    assert bootstrap_ci(accuracy, y, predictions, n=100, seed=13) == bootstrap_ci(
        accuracy, y, predictions, n=100, seed=13
    )
    assert paired_bootstrap_delta(accuracy, y, predictions, predictions, n=100) == (0, 0, 0)
    mean, low, high = paired_bootstrap_delta(accuracy, y, [1, 0, 1, 0], y, n=100)
    assert mean == low == high == 1
    with pytest.raises(ValueError, match="finite"):
        bootstrap_ci(lambda gold, pred: math.nan, y, predictions, n=2)
