"""n-sample agreement and the text-layer cap. Pure functions."""

import math
from collections import Counter
from collections.abc import Sequence

from latch.contracts import FIELD_KINDS, FieldKind, FieldName


def agreement(values: Sequence[str | None]) -> tuple[str | None, float]:
    """Majority canonical value and its agreement score in [0, 1].

    count == n → 1.0; count > n/2 → count/n floored to 2dp (2/3 → 0.66); otherwise
    (None, 0.0). None is a vote like any other: unanimous None (field absent) → (None, 1.0).
    """
    n = len(values)
    if n == 0:
        return None, 0.0
    value, count = Counter(values).most_common(1)[0]
    if count == n:
        return value, 1.0
    if count * 2 > n:
        return value, math.floor(count * 100 / n) / 100
    return None, 0.0


def final_confidence(name: FieldName, agree: float, found: bool | None, *, cap: float) -> float:
    """Agreement, capped at `cap` for a money/date value the samples agree on but that is
    not printed anywhere in the text layer."""
    if FIELD_KINDS[name] in (FieldKind.MONEY, FieldKind.DATE) and found is False:
        return min(agree, cap)
    return agree
