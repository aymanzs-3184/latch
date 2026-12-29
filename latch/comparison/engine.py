"""Pure clause alignment and exact text differences. Similarity never decides legality."""

import re
import unicodedata
from collections import defaultdict, deque
from collections.abc import Sequence
from difflib import SequenceMatcher

import numpy as np
from numpy.typing import NDArray

from .schema import Change, Section, TextSpan

# Conservative pairing heuristics, not calibrated probabilities or legal thresholds.
MIN_SCORE = 0.67
MIN_MARGIN = 0.035
LONG_DIFF_TOKENS = 2000
_TOKENS = re.compile(r"\s+|\w+|[^\w\s]", re.UNICODE)


def canonical(text: str) -> str:
    """Ignore Unicode presentation and whitespace only; preserve numbers, case and negation."""
    return " ".join(unicodedata.normalize("NFKC", text).split())


def text_diff(old: str, new: str) -> tuple[tuple[TextSpan, ...], tuple[TextSpan, ...]]:
    """Lossless word/punctuation spans; concatenating either side reconstructs that input."""
    a, b = _TOKENS.findall(old), _TOKENS.findall(new)
    left: list[TextSpan] = []
    right: list[TextSpan] = []
    # Long full-document streams can contain thousands of repeated boilerplate tokens.
    # Autojunk bounds that case; every input character still appears in the output.
    for tag, i, j, k, end in SequenceMatcher(
        None, a, b, autojunk=len(a) > LONG_DIFF_TOKENS
    ).get_opcodes():
        if tag in {"equal", "replace", "delete"}:
            left.append(
                TextSpan(kind="equal" if tag == "equal" else "delete", text="".join(a[i:j]))
            )
        if tag in {"equal", "replace", "insert"}:
            right.append(
                TextSpan(kind="equal" if tag == "equal" else "insert", text="".join(b[k:end]))
            )
    return tuple(left), tuple(right)


def _pair_remaining(
    old: Sequence[Section],
    new: Sequence[Section],
    old_ids: list[int],
    new_ids: list[int],
    similarities: NDArray[np.float32],
) -> list[tuple[int, int]]:
    """Mutually best candidates only; close alternatives remain unmatched for manual review."""
    candidates: dict[tuple[int, int], float] = {}
    for i in old_ids:
        ranked = sorted(new_ids, key=lambda j: -float(similarities[i, j]))[:5]
        for j in ranked:
            lexical = SequenceMatcher(
                None, canonical(old[i].text), canonical(new[j].text), autojunk=False
            ).ratio()
            semantic = max(0.0, float(similarities[i, j]))
            score = max(lexical * 0.98, semantic * 0.80 + lexical * 0.20)
            if score >= MIN_SCORE:
                candidates[i, j] = score
    pairs: list[tuple[int, int]] = []
    for (i, j), score in sorted(candidates.items(), key=lambda item: (-item[1], item[0])):
        alternatives = [
            v for (a, b), v in candidates.items() if (a == i or b == j) and (a, b) != (i, j)
        ]
        if alternatives and score - max(alternatives) < MIN_MARGIN:
            continue
        if any(a == i or b == j for a, b in pairs):
            continue
        pairs.append((i, j))
    return pairs


def compare_sections(
    old: Sequence[Section],
    new: Sequence[Section],
    similarities: NDArray[np.float32],
) -> tuple[Change, ...]:
    """Align one-to-one; cosine matrix shape is (old sections, new sections).

    Split/merged and uncertain matches remain additions/removals, never an invented edit.
    New-side order is retained; unmatched old sections follow in old-side order.
    """
    if similarities.shape != (len(old), len(new)) or not np.isfinite(similarities).all():
        raise ValueError("invalid_similarity_matrix")
    lookup: dict[str, deque[int]] = defaultdict(deque)
    for j, section in enumerate(new):
        lookup[canonical(section.text)].append(j)
    pairs: list[tuple[int, int]] = []
    for i, section in enumerate(old):
        if matches := lookup[canonical(section.text)]:
            pairs.append((i, matches.popleft()))
    used_old, used_new = {i for i, _ in pairs}, {j for _, j in pairs}
    pairs.extend(
        _pair_remaining(
            old,
            new,
            [i for i in range(len(old)) if i not in used_old],
            [j for j in range(len(new)) if j not in used_new],
            similarities,
        )
    )
    by_new = {j: i for i, j in pairs}
    used_old = {i for i, _ in pairs}
    old_ranks = {i: rank for rank, (i, _) in enumerate(sorted(pairs))}
    new_ranks = {i: rank for rank, (i, _) in enumerate(sorted(pairs, key=lambda p: p[1]))}
    changes: list[Change] = []
    for j, section in enumerate(new):
        if j not in by_new:
            changes.append(Change(kind="added", new=section))
            continue
        i = by_new[j]
        equal = canonical(old[i].text) == canonical(section.text)
        left, right = ((), ()) if equal else text_diff(old[i].text, section.text)
        changes.append(
            Change(
                kind="unchanged" if equal else "modified",
                old=old[i],
                new=section,
                old_spans=left,
                new_spans=right,
                moved=old_ranks[i] != new_ranks[i],
            )
        )
    changes.extend(Change(kind="removed", old=old[i]) for i in range(len(old)) if i not in used_old)
    return tuple(changes)
