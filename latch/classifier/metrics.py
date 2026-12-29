"""Pure metrics shared with evaluation; no model clients or legal decisions."""

import math
import random
from collections.abc import Callable, Sequence
from typing import TypedDict

from latch.contracts import ClauseCategory, Risk

from .threshold import validate_scores

MIN_RESAMPLES = 2


class LabelMetrics(TypedDict):
    precision: float
    recall: float
    f1: float
    support: int


class CategoryReport(TypedDict):
    macro_f1: float
    per_label: dict[str, LabelMetrics]
    labels: list[str]
    confusion: list[list[int]]


def category_report(
    gold: Sequence[ClauseCategory], predicted: Sequence[ClauseCategory]
) -> CategoryReport:
    """Per-category precision/recall/F1 and macro-F1 over all seven categories."""
    if not gold or len(gold) != len(predicted):
        raise ValueError("labels must be nonempty and paired")
    labels = list(ClauseCategory)
    confusion = [
        [sum(g == a and p == b for g, p in zip(gold, predicted, strict=True)) for b in labels]
        for a in labels
    ]
    per_label: dict[str, LabelMetrics] = {}
    for index, label in enumerate(labels):
        tp = confusion[index][index]
        support, proposed = sum(confusion[index]), sum(row[index] for row in confusion)
        precision, recall = tp / proposed if proposed else 0.0, tp / support if support else 0.0
        per_label[label.value] = {
            "precision": precision,
            "recall": recall,
            "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
            "support": support,
        }
    return {
        "macro_f1": sum(row["f1"] for row in per_label.values()) / len(labels),
        "per_label": per_label,
        "labels": [label.value for label in labels],
        "confusion": confusion,
    }


def risk_report(
    gold: Sequence[Risk], scores: Sequence[float], tau: float
) -> dict[str, float | int | None]:
    """Binary metrics; AUPRC is average precision with ties grouped by score."""
    validate_scores(gold, scores)
    if not math.isfinite(tau) or not 0 <= tau <= 1:
        raise ValueError("threshold must be in [0,1]")
    positives = sum(label == Risk.REVIEW for label in gold)
    negatives = len(gold) - positives
    tp = sum(
        label == Risk.REVIEW and score >= tau for label, score in zip(gold, scores, strict=True)
    )
    fp = sum(label == Risk.OK and score >= tau for label, score in zip(gold, scores, strict=True))
    ap = 0.0
    found, seen = 0, 0
    for score in sorted(set(scores), reverse=True):
        labels = [label for label, value in zip(gold, scores, strict=True) if value == score]
        added = sum(label == Risk.REVIEW for label in labels)
        found += added
        seen += len(labels)
        if positives:
            ap += added / positives * found / seen
    return {
        "precision": tp / (tp + fp) if tp + fp else 0.0,
        "recall": tp / positives if positives else None,
        "auprc": ap if positives else None,
        "false_flag_rate": fp / negatives if negatives else None,
        "positives": positives,
        "negatives": negatives,
    }


def cohen_kappa[T](first: Sequence[T], second: Sequence[T]) -> float | None:
    """Independent annotator agreement; None when marginal chance agreement is 1."""
    if not first or len(first) != len(second):
        raise ValueError("annotations must be nonempty and paired")
    n = len(first)
    observed = sum(a == b for a, b in zip(first, second, strict=True)) / n
    classes = [
        label for i, label in enumerate([*first, *second]) if label not in [*first, *second][:i]
    ]
    expected = sum(first.count(label) * second.count(label) for label in classes) / n**2
    return (observed - expected) / (1 - expected) if expected < 1 else None


def _quantile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    low, high = math.floor(position), math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def bootstrap_ci[T, P](
    metric: Callable[[Sequence[T], Sequence[P]], float],
    gold: Sequence[T],
    predicted: Sequence[P],
    n: int = 1000,
    seed: int = 0,
) -> tuple[float, float]:
    """Paired row resampling; deterministic percentile 95% interval."""
    if not gold or len(gold) != len(predicted) or n < MIN_RESAMPLES:
        raise ValueError("paired nonempty rows and >=2 resamples required")
    rng = random.Random(seed)  # noqa: S311 - seeded statistical resampling, no secrets
    values = []
    for _ in range(n):
        indices = rng.choices(range(len(gold)), k=len(gold))
        values.append(metric([gold[i] for i in indices], [predicted[i] for i in indices]))
    if not all(math.isfinite(value) for value in values):
        raise ValueError("bootstrap metric must be finite")
    return _quantile(values, 0.025), _quantile(values, 0.975)


def paired_bootstrap_delta[T, P](
    metric: Callable[[Sequence[T], Sequence[P]], float],
    gold: Sequence[T],
    baseline: Sequence[P],
    encoder: Sequence[P],
    *,
    n: int = 2000,
    seed: int = 0,
) -> tuple[float, float, float]:
    """Encoder-minus-baseline mean and 95% CI from identical sampled row indices."""
    if not gold or len(gold) != len(baseline) or len(gold) != len(encoder) or n < MIN_RESAMPLES:
        raise ValueError("three paired nonempty vectors and >=2 resamples required")
    rng = random.Random(seed)  # noqa: S311 - seeded statistical resampling, no secrets
    values = []
    for _ in range(n):
        indices = rng.choices(range(len(gold)), k=len(gold))
        y = [gold[i] for i in indices]
        values.append(
            metric(y, [encoder[i] for i in indices]) - metric(y, [baseline[i] for i in indices])
        )
    if not all(math.isfinite(value) for value in values):
        raise ValueError("bootstrap metric must be finite")
    return sum(values) / n, _quantile(values, 0.025), _quantile(values, 0.975)
