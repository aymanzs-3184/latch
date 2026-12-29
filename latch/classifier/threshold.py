"""Choose a validation-only question-worthiness threshold for a false-flag budget."""

import math
from collections.abc import Sequence

from latch.contracts import Risk


def validate_scores(gold: Sequence[Risk], scores: Sequence[float]) -> None:
    """Require paired, nonempty labels and finite probabilities in [0, 1]."""
    if not gold or len(gold) != len(scores):
        raise ValueError("labels and scores must be nonempty and paired")
    if any(not math.isfinite(score) or not 0 <= score <= 1 for score in scores):
        raise ValueError("risk scores must be finite probabilities")


def choose_threshold(gold: Sequence[Risk], scores: Sequence[float], budget: float = 0.02) -> float:
    """Lowest >= threshold with P(review|gold ok)<=budget; refuses unsupported validation."""
    validate_scores(gold, scores)
    if not 0 <= budget <= 1 or set(gold) != set(Risk):
        raise ValueError("budget needs [0,1] and validation needs both risk classes")
    above_max = math.nextafter(max(scores), math.inf)
    candidates = sorted({0.0, 1.0, *scores, *([above_max] if above_max <= 1 else [])})
    negatives = sum(label == Risk.OK for label in gold)
    for threshold in candidates:
        false = sum(
            label == Risk.OK and score >= threshold
            for label, score in zip(gold, scores, strict=True)
        )
        if false / negatives <= budget:
            return threshold
    raise ValueError("no threshold in [0,1] satisfies the false-flag budget")
