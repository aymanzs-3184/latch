"""How an updated lease moves the items of its old version's check. Pure; no I/O.

Inputs are two finished lease checks: each one's Report (the words the student reads), its
Determination (rule results and flags) and its clauses. Legality stays with the rule engine:
an item counts as removed or added only by comparing outcomes the engine and the classifier
already produced. Anything one side could not assess is "unclear" and is credited to neither.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from latch.contracts import (
    Clause,
    Determination,
    Flag,
    Outcome,
    Report,
    ReportItem,
    RuleResult,
    Severity,
)

from .engine import compare_sections
from .schema import RiskChange, RiskChangeKind, RiskComparison, RiskReason, Section, SeverityCounts
from .semantic import ModelUnavailable

ASSESSED_CLEAR = {Outcome.COMPLIANT, Outcome.NOT_APPLICABLE}  # assessed, nothing flagged
RANK = {Severity.LOW: 0, Severity.MEDIUM: 1, Severity.HIGH: 2}
KIND_ORDER: dict[RiskChangeKind, int] = {
    "removed": 0,
    "added": 1,
    "reduced": 2,
    "increased": 3,
    "remaining": 4,
    "unclear": 5,
}


@dataclass(frozen=True, slots=True)
class CheckedLease:
    """One finished check: what the student was shown, and the engine output behind it."""

    report: Report
    determination: Determination
    clauses: Sequence[Clause]


def clause_similarities(
    encode: Callable[[Sequence[str]], NDArray[np.float32]],
    old: Sequence[str],
    new: Sequence[str],
) -> NDArray[np.float32]:
    """Cosine matrix (old x new) from the local embedder; zeros (lexical matching only) when
    the model is not prepared on this server."""
    if not old or not new:
        return np.zeros((len(old), len(new)), dtype=np.float32)
    try:
        vectors = encode([*old, *new])
    except ModelUnavailable:
        return np.zeros((len(old), len(new)), dtype=np.float32)
    return np.asarray(vectors[: len(old)] @ vectors[len(old) :].T, dtype=np.float32)


def compare_risk(
    old: CheckedLease, new: CheckedLease, similarities: NDArray[np.float32]
) -> RiskComparison:
    """Follow every report item of both checks; `similarities` is (old clauses, new clauses)."""
    changes = [*_rule_changes(old, new), *_clause_changes(old, new, similarities)]
    changes.sort(key=lambda c: (KIND_ORDER[c.kind], -RANK[_item(c).severity], _item(c).flag_id))
    removed = _count(c.old for c in changes if c.kind == "removed")
    added = _count(c.new for c in changes if c.kind == "added")
    better = any(c.kind in ("removed", "reduced") for c in changes)
    worse = any(c.kind in ("added", "increased") for c in changes)
    direction = (
        ("mixed" if worse else "improved") if better else ("worsened" if worse else "unchanged")
    )
    return RiskComparison(
        direction=direction,
        removed=removed,
        added=added,
        changes=tuple(changes),
        old_report=old.report,
        new_report=new.report,
    )


def _item(change: RiskChange) -> ReportItem:
    item = change.new or change.old
    if item is None:  # every change carries at least one item
        raise ValueError("empty risk change")
    return item


def _count(items: Iterable[ReportItem | None]) -> SeverityCounts:
    counts = dict.fromkeys(("high", "medium", "low"), 0)
    for item in items:
        if item is not None:
            counts[item.severity.value] += 1
    return SeverityCounts(**counts)


Origin = Literal["rule", "clause"]


def _items(lease: CheckedLease, origin: Origin) -> dict[str, tuple[Flag, ReportItem]]:
    """Shown items of one origin, keyed by rule id or clause id."""
    flags = {f.flag_id: f for f in lease.determination.flags}
    out: dict[str, tuple[Flag, ReportItem]] = {}
    for item in lease.report.items:
        flag = flags.get(item.flag_id)
        if flag is None or (flag.origin == "rule") != (origin == "rule"):
            continue
        key = flag.rule_id if origin == "rule" else flag.clause_id
        if key is not None:
            out[key] = (flag, item)
    return out


def _both(o: ReportItem, n: ReportItem, reason: RiskReason, origin: Origin) -> RiskChange:
    kind: RiskChangeKind = "remaining"
    if RANK[n.severity] < RANK[o.severity]:
        kind = "reduced"
    elif RANK[n.severity] > RANK[o.severity]:
        kind = "increased"
    return RiskChange(kind=kind, reason=reason, origin=origin, old=o, new=n)


def _rule_changes(old: CheckedLease, new: CheckedLease) -> list[RiskChange]:
    """A rule item disappears as `removed` only if the rule assessed the updated lease and
    found nothing; appears as `added` only if it assessed the old one and found nothing."""
    before, after = _items(old, "rule"), _items(new, "rule")
    old_results: dict[str, RuleResult] = {r.rule_id: r for r in old.determination.results}
    new_results: dict[str, RuleResult] = {r.rule_id: r for r in new.determination.results}
    changes: list[RiskChange] = []
    for rule_id in sorted(before.keys() | after.keys()):
        o = before[rule_id][1] if rule_id in before else None
        n = after[rule_id][1] if rule_id in after else None
        if o and n:
            changes.append(_both(o, n, "rule_assessed", "rule"))
            continue
        other = (new_results if o else old_results).get(rule_id)
        clear = other is not None and other.enabled and other.outcome in ASSESSED_CLEAR
        kind: RiskChangeKind = ("removed" if o else "added") if clear else "unclear"
        reason: RiskReason = "rule_assessed" if clear else "rule_not_assessed"
        changes.append(RiskChange(kind=kind, reason=reason, origin="rule", old=o, new=n))
    return changes


def _clause_changes(
    old: CheckedLease, new: CheckedLease, similarities: NDArray[np.float32]
) -> list[RiskChange]:
    """Flagged clauses followed through the comparison's own one-to-one clause alignment.

    Unchanged wording is never credited to the update: if the same text is flagged in one
    check only (model variation), it is `remaining`, shown with whichever item exists."""
    sections = [
        [Section(text=c.text, page=c.page, ordinal=i) for i, c in enumerate(lease.clauses)]
        for lease in (old, new)
    ]
    pairs: dict[int, tuple[int, bool]] = {}  # old index -> (new index, same wording)
    for change in compare_sections(sections[0], sections[1], similarities):
        if change.old is not None and change.new is not None:
            pairs[change.old.ordinal] = (change.new.ordinal, change.kind == "unchanged")
    reverse = {j: (i, same) for i, (j, same) in pairs.items()}
    old_ids = [c.clause_id for c in old.clauses]
    new_ids = [c.clause_id for c in new.clauses]
    before, after = _items(old, "clause"), _items(new, "clause")
    changes: list[RiskChange] = []
    matched_new: set[str] = set()
    for i, clause_id in enumerate(old_ids):
        if clause_id not in before:
            continue
        o = before[clause_id][1]
        if i not in pairs:
            gone = RiskChange(kind="removed", reason="clause_removed", origin="clause", old=o)
            changes.append(gone)
            continue
        j, same = pairs[i]
        reason: RiskReason = "same_wording" if same else "clause_reworded"
        if new_ids[j] in after:
            matched_new.add(new_ids[j])
            changes.append(_both(o, after[new_ids[j]][1], reason, "clause"))
        else:
            kind: RiskChangeKind = "remaining" if same else "removed"
            changes.append(RiskChange(kind=kind, reason=reason, origin="clause", old=o))
    for j, clause_id in enumerate(new_ids):
        if clause_id not in after or clause_id in matched_new:
            continue
        n = after[clause_id][1]
        if j not in reverse:
            changes.append(RiskChange(kind="added", reason="clause_added", origin="clause", new=n))
            continue
        same = reverse[j][1]
        changes.append(
            RiskChange(
                kind="remaining" if same else "added",
                reason="same_wording" if same else "clause_reworded",
                origin="clause",
                new=n,
            )
        )
    return changes
