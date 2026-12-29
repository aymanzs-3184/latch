"""L4 — versions x sections -> section_intervals. See docs/plans/legal.md "Intervals".

Turns "here is the text of every section in every version" into "here is the date range
over which each wording of each section applied". That is what lets the report quote a
2019 lease the law as it stood in 2019, and what tells `rulegen` which sections actually
changed at a boundary.

The interval is **half-open**: `valid_from` inclusive, `valid_to` exclusive, so the version
that commences on a boundary day owns that day and no day is covered twice.

A section missing from a version has been repealed, so its interval closes at that
version's commencement. If it comes back later it opens a fresh interval — correct, since
the text in between genuinely did not exist.

Versions are identified by **label** (`"079A"`), not by number: see `versions.py` for why.
"""

from __future__ import annotations

import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from latch.legal.versions import VersionMeta, sort_versions


@dataclass
class Interval:
    """One wording of one section, and the dates it applied over."""

    act_id: str
    section_id: str
    text_sha: str
    valid_from: date
    valid_to: date | None  # exclusive; None = still current
    first_ver: str  # version label where this wording first appeared
    last_ver: str  # version label where it was last seen

    def covers(self, on: date) -> bool:
        return self.valid_from <= on and (self.valid_to is None or on < self.valid_to)


def build_intervals(
    versions: Sequence[VersionMeta],
    shas: Mapping[str, Mapping[str, str]],
) -> list[Interval]:
    """Collapse per-version section hashes into validity intervals.

    `versions` may span several instruments; `shas` maps a version label to that version's
    `{section_id: text_sha}`. Each instrument is processed independently, because a
    section number means something different in each one.

    Returns intervals sorted by (act_id, section_id, valid_from). A section whose text
    never changes yields exactly one interval, open-ended.
    """
    out: list[Interval] = []
    for act_id in sorted({v.act_id for v in versions}):
        group = [v for v in sort_versions(versions) if v.act_id == act_id]
        out.extend(_intervals_for_instrument(act_id, group, shas))
    return sorted(out, key=lambda i: (i.act_id, i.section_id, i.valid_from))


def _intervals_for_instrument(
    act_id: str,
    group: Sequence[VersionMeta],
    shas: Mapping[str, Mapping[str, str]],
) -> list[Interval]:
    open_: dict[str, Interval] = {}
    out: list[Interval] = []
    for version in group:
        present = shas.get(version.version_label, {})
        for section_id, sha in present.items():
            current = open_.get(section_id)
            if current is not None and current.text_sha == sha:
                current.last_ver = version.version_label  # unchanged: extend
                continue
            if current is not None:  # reworded: close the old interval here
                current.valid_to = version.effective_from
                out.append(current)
            open_[section_id] = Interval(
                act_id=act_id,
                section_id=section_id,
                text_sha=sha,
                valid_from=version.effective_from,
                valid_to=None,
                first_ver=version.version_label,
                last_ver=version.version_label,
            )
        for section_id in list(open_.keys() - present.keys()):  # repealed / removed
            current = open_.pop(section_id)
            current.valid_to = version.effective_from
            out.append(current)
    out.extend(open_.values())
    return out


def changed_at(intervals: Sequence[Interval], act_id: str, on: date) -> list[str]:
    """Section ids whose wording changed exactly at `on` — one version's worth of change.

    This is what `python -m latch.legal changed --version N` reports, and what
    `rulegen/targets.py` uses to decide which rules need a new version file.
    """
    return sorted({i.section_id for i in intervals if i.act_id == act_id and i.valid_from == on})


def sha_on(intervals: Sequence[Interval], act_id: str, section_id: str, on: date) -> str | None:
    """The text_sha of a section as at `on`, or None if it did not exist then."""
    for interval in intervals:
        if interval.act_id == act_id and interval.section_id == section_id and interval.covers(on):
            return interval.text_sha
    return None


def coverage_problems(intervals: Sequence[Interval]) -> list[str]:
    """Overlaps or ordering faults within one section — the DB exclusion constraint in code.

    `section_intervals` carries a GiST exclusion constraint that rejects overlaps, so a
    violation here would fail the insert. Catching it first gives a readable message.
    """
    problems: list[str] = []
    by_section: dict[tuple[str, str], list[Interval]] = {}
    for interval in intervals:
        by_section.setdefault((interval.act_id, interval.section_id), []).append(interval)
    for (act_id, section_id), group in sorted(by_section.items()):
        ordered = sorted(group, key=lambda i: i.valid_from)
        for earlier, later in itertools.pairwise(ordered):
            if earlier.valid_to is None:
                problems.append(
                    f"{act_id} s{section_id}: an open interval from {earlier.valid_from} "
                    f"is followed by one from {later.valid_from}"
                )
            elif earlier.valid_to > later.valid_from:
                problems.append(f"{act_id} s{section_id}: intervals overlap at {later.valid_from}")
        for interval in ordered:
            if interval.valid_to is not None and interval.valid_to <= interval.valid_from:
                problems.append(
                    f"{act_id} s{section_id}: interval ends {interval.valid_to} "
                    f"on or before it starts {interval.valid_from}"
                )
    return problems


__all__ = ["Interval", "build_intervals", "changed_at", "coverage_problems", "sha_on"]
