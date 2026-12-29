"""Stage 4 — collapse the per-date snapshots into the handful of intervals a rule really has.

Spec: `docs/plans/rule_authoring.md` §3 stage 4. A rule's text changes exactly when the tuple
of its target sections' `text_sha` changes. Stage 3 walked every commencement date of every
instrument; this stage walks that list once and closes an interval whenever the fingerprint
moves. 163 instrument versions become 2-6 intervals per rule, which is the difference between
a handful of model calls and a hopeless number of them.

Two properties the rest of the generator depends on:

- **boundaries are real commencement dates.** An interval's `start` is a snapshot date, and
  every snapshot date came from `versions.json`. V8 re-checks this against the index rather
  than trusting it.
- **the instrument version that opened an interval is recorded** (`boundary`), because a rule
  version has to be able to say *why* it starts when it does — and the cause is often a
  regulation, not the Act.

`end` is **exclusive**, matching `RuleSpec.effective_to`.
"""

from __future__ import annotations

import itertools
import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from rulegen.corpus import Corpus
from rulegen.discover import Snapshot, Target

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Boundary:
    """The instrument version whose commencement opened an interval."""

    act_id: str
    version_no: int
    version_label: str

    def to_json(self) -> dict[str, Any]:
        return {
            "act_id": self.act_id,
            "version_no": self.version_no,
            "version_label": self.version_label,
        }


@dataclass(frozen=True, slots=True)
class Interval:
    """One period over which a rule's source text is constant."""

    rule_id: str
    interval_id: str  # "vic.bond.maximum@2021-03-29" — stable across re-runs
    start: date
    end: date | None  # EXCLUSIVE; None = still current
    targets: tuple[Target, ...]
    boundary: Boundary | None
    dates: tuple[date, ...]  # every snapshot date this interval absorbed
    renumbered: dict[str, str]
    missing_seeds: tuple[str, ...]
    unexpected_candidates: tuple[str, ...]

    @property
    def no_source(self) -> bool:
        """No provision could be resolved: the rule cannot be assessed over this period."""
        return not self.targets

    @property
    def instruments(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(t.act_id for t in self.targets))

    def to_json(self) -> dict[str, Any]:
        return {
            "interval_id": self.interval_id,
            "start": self.start.isoformat(),
            "end": self.end.isoformat() if self.end else None,
            "targets": [t.to_json() for t in self.targets],
            "boundary": self.boundary.to_json() if self.boundary else None,
            "dates": [d.isoformat() for d in self.dates],
            "renumbered": self.renumbered,
            "missing_seeds": list(self.missing_seeds),
            "unexpected_candidates": list(self.unexpected_candidates),
        }


def build_intervals(
    snapshots: Sequence[Snapshot],
    corpus: Corpus,
    *,
    seed_instruments: Sequence[str] = (),
) -> list[Interval]:
    """Collapse snapshots (in date order) into intervals.

    Consecutive snapshots with the same `sha_tuple` become one interval. `missing_seeds` and
    `unexpected_candidates` are **unioned** across the snapshots an interval absorbs: a
    section outside the source set changing is not a reason to split the rule, but it is a
    reason to withhold `machine_verified`, so the warning must survive the merge.
    """
    if not snapshots:
        return []
    ordered = sorted(snapshots, key=lambda s: s.on)
    out: list[Interval] = []
    previous: Snapshot | None = None

    for _fingerprint, group_iter in itertools.groupby(ordered, key=lambda s: s.sha_tuple):
        group = list(group_iter)
        first = group[0]
        boundary = _boundary(first, previous, corpus, seed_instruments)
        out.append(
            Interval(
                rule_id=first.rule_id,
                interval_id=f"{first.rule_id}@{first.on.isoformat()}",
                start=first.on,
                end=None,  # filled in below
                targets=first.targets,
                boundary=boundary,
                dates=tuple(s.on for s in group),
                renumbered=dict(first.renumbered),
                missing_seeds=_union(s.missing_seeds for s in group),
                unexpected_candidates=_union(s.unexpected_candidates for s in group),
            )
        )
        previous = group[-1]

    return _close(out)


def _union(values: Iterable[Sequence[str]]) -> tuple[str, ...]:
    return tuple(sorted({v for seq in values for v in seq}))


def _close(intervals: Sequence[Interval]) -> list[Interval]:
    """Set each interval's exclusive `end` to the next one's `start`; the last stays open."""
    out: list[Interval] = []
    for current, following in itertools.zip_longest(intervals, intervals[1:]):
        out.append(
            Interval(
                rule_id=current.rule_id,
                interval_id=current.interval_id,
                start=current.start,
                end=following.start if following is not None else None,
                targets=current.targets,
                boundary=current.boundary,
                dates=current.dates,
                renumbered=current.renumbered,
                missing_seeds=current.missing_seeds,
                unexpected_candidates=current.unexpected_candidates,
            )
        )
    return out


def _boundary(
    snapshot: Snapshot,
    previous: Snapshot | None,
    corpus: Corpus,
    seed_instruments: Sequence[str],
) -> Boundary | None:
    """Which instrument version opened this interval.

    The cause has to be an instrument that **commenced a new version on this very date** and
    whose own sections are among the ones that changed. Where several qualify (two instruments
    commencing the same day — `rta1997vic` v098 and `rtr2021vic` v001 both start 2021-03-29)
    a seed instrument wins, then the alphabetically first, so the choice is deterministic.
    Every candidate is logged, and V9 re-checks that the text really did change here.
    """
    if not snapshot.commencing:
        return None
    changed = _changed_instruments(snapshot, previous)
    candidates = [a for a in sorted(snapshot.commencing) if not changed or a in changed]
    if not candidates:
        candidates = sorted(snapshot.commencing)
    preferred = [a for a in candidates if a in seed_instruments]
    act_id = (preferred or candidates)[0]
    if len(candidates) > 1:
        log.info(
            "%s interval starting %s: %d instruments commenced that day (%s); attributing to %s",
            snapshot.rule_id,
            snapshot.on,
            len(candidates),
            ", ".join(candidates),
            act_id,
        )
    label = snapshot.commencing[act_id]
    meta = next(v for v in corpus.versions(act_id) if v.version_label == label)
    return Boundary(act_id=act_id, version_no=meta.version_no, version_label=label)


def _changed_instruments(snapshot: Snapshot, previous: Snapshot | None) -> set[str]:
    """Instruments whose target text differs from the previous snapshot's."""
    if previous is None:
        return {t.act_id for t in snapshot.targets}
    before = dict.fromkeys((t.act_id, t.section_id) for t in previous.targets)
    before_shas = {(t.act_id, t.section_id): t.text_sha for t in previous.targets}
    now = {(t.act_id, t.section_id): t.text_sha for t in snapshot.targets}
    changed = {k[0] for k in set(before) ^ set(now)}
    changed |= {k[0] for k in now if k in before_shas and before_shas[k] != now[k]}
    return changed


def rta_version_on(corpus: Corpus, on: date, act_id: str = "rta1997vic") -> int:
    """The Act version in force on `on` — `RuleSpec.act_version`.

    A lettered version (`079A`) has no integer of its own, so its numeric part is used: the
    frozen contract types `Citation.act_version` as `int`. Recorded in `docs/DATA.md`.
    """
    meta = corpus.version_on(act_id, on)
    if meta is None:
        raise ValueError(f"{act_id} has no version in force on {on}")
    return meta.version_no


__all__ = ["Boundary", "Interval", "build_intervals", "rta_version_on"]
