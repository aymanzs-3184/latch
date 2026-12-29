"""L2 — the version index: which versions of an instrument exist, and when each applied.

`latch/legal/data/versions.json` is committed and is the answer to "what did version N
commence on". `tests/architecture/test_rule_dates_match_act_versions.py` reads it, so every
rule version's effective date has to equal a real commencement date.

Discovery and downloading live in `rulegen/acquire.py` (an offline build tool that may use
the network). This module owns the **index**: building it from what acquire found, writing
it, and verifying it offline.

### Version labels are not a sequence

Three things the live site does that the code must not assume away, all confirmed against
legislation.vic.gov.au on 2026-10-01:

- The Act's versions run **010 to 114 with 17 numbers missing** — 013-019, 028, 029, 036-039,
  058, 059, 068, 069 simply do not exist.
- One version carries a letter: **079A**, between 079 and 080.
- There are **89** versions, not 114. The number is an identifier, not a count.

So a version's identity is its **label** (`"079A"`), and `version_no` is only the numeric
part, used for ordering and for `Citation.act_version`, which the frozen contract types as
`int`. A lettered version therefore cites as its base number; the label keeps the two rows
distinct everywhere inside this package. Recorded in `docs/DATA.md`.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
import zipfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Final

LABEL_RE: Final = re.compile(r"^(\d+)([A-Z]?)$")

# The two commencement dates the whole rule pack is anchored on (docs/plans/legal.md).
# If the site ever disagrees with these, `verify` fails loudly rather than quietly
# re-dating every rule.
PINNED: Final[dict[str, dict[str, date]]] = {
    "rta1997vic": {
        "098": date(2021, 3, 29),  # Residential Tenancies Amendment Act 2018 commencement
        "111": date(2025, 11, 25),  # 90-day rent-increase notice
    }
}


class VersionIndexError(Exception):
    """The index contradicts itself or the dates the rules depend on."""


@dataclass(frozen=True, order=False)
class VersionMeta:
    """One consolidated version of one instrument.

    `effective_from` is the day the version came into force (inclusive); `effective_to` is
    the next version's `effective_from` (**exclusive**), or None for the current version.
    """

    act_id: str
    version_label: str  # "098", "079A" — the site's own identifier
    effective_from: date
    effective_to: date | None
    source_url: str
    document_url: str
    sha256: str
    retrieved_at: datetime
    filename: str

    @property
    def version_no(self) -> int:
        """The numeric part, for ordering and for `Citation.act_version` (typed `int`)."""
        match = LABEL_RE.match(self.version_label)
        if match is None:
            raise VersionIndexError(f"unparsable version label: {self.version_label!r}")
        return int(match.group(1))

    @property
    def sort_key(self) -> tuple[int, str]:
        """079 sorts before 079A, which sorts before 080."""
        match = LABEL_RE.match(self.version_label)
        if match is None:
            raise VersionIndexError(f"unparsable version label: {self.version_label!r}")
        return (int(match.group(1)), match.group(2))

    def covers(self, on: date) -> bool:
        """True if this version was in force on `on` (from inclusive, to exclusive)."""
        return self.effective_from <= on and (self.effective_to is None or on < self.effective_to)

    def to_json(self) -> dict[str, object]:
        return {
            "act_id": self.act_id,
            "version_label": self.version_label,
            "version_no": self.version_no,
            "effective_from": self.effective_from.isoformat(),
            "effective_to": self.effective_to.isoformat() if self.effective_to else None,
            "source_url": self.source_url,
            "document_url": self.document_url,
            "sha256": self.sha256,
            "retrieved_at": self.retrieved_at.isoformat(),
            "filename": self.filename,
        }

    @classmethod
    def from_json(cls, raw: dict[str, object]) -> VersionMeta:
        to = raw.get("effective_to")
        return cls(
            act_id=str(raw["act_id"]),
            version_label=str(raw["version_label"]),
            effective_from=date.fromisoformat(str(raw["effective_from"])),
            effective_to=date.fromisoformat(str(to)) if to else None,
            source_url=str(raw["source_url"]),
            document_url=str(raw["document_url"]),
            sha256=str(raw["sha256"]),
            retrieved_at=datetime.fromisoformat(str(raw["retrieved_at"])),
            filename=str(raw["filename"]),
        )


def sort_versions(versions: Iterable[VersionMeta]) -> list[VersionMeta]:
    """Instrument, then version number, then letter."""
    return sorted(versions, key=lambda v: (v.act_id, *v.sort_key))


def close_intervals(versions: Sequence[VersionMeta]) -> list[VersionMeta]:
    """Set each version's `effective_to` to the next version's `effective_from`.

    The last version of each instrument keeps `effective_to=None`, meaning "still current".
    Computed rather than trusted, so the index can never claim a gap or an overlap that
    the commencement dates don't support.
    """
    out: list[VersionMeta] = []
    ordered = sort_versions(versions)
    for i, version in enumerate(ordered):
        following = ordered[i + 1] if i + 1 < len(ordered) else None
        if following is not None and following.act_id == version.act_id:
            out.append(replace(version, effective_to=following.effective_from))
        else:
            out.append(replace(version, effective_to=None))
    return out


def write_index(versions: Sequence[VersionMeta], path: Path) -> None:
    """Write versions.json, sorted and with intervals closed.

    Deterministic: the same inputs give a byte-identical file, so a re-run with no new
    versions produces no diff.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [v.to_json() for v in close_intervals(versions)]
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n")


def read_index(path: Path) -> list[VersionMeta]:
    """Read versions.json back."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [VersionMeta.from_json(entry) for entry in raw]


def by_instrument(versions: Iterable[VersionMeta]) -> dict[str, list[VersionMeta]]:
    """Group into {act_id: [versions in order]}."""
    grouped: dict[str, list[VersionMeta]] = {}
    for version in sort_versions(versions):
        grouped.setdefault(version.act_id, []).append(version)
    return grouped


def missing_numbers(versions: Sequence[VersionMeta]) -> list[int]:
    """Version numbers absent from the run, e.g. [13, 14, …] for the Act.

    Reported by `verify`, never treated as an error: the gaps are the site's own numbering,
    not a failed download.
    """
    numbers = {v.version_no for v in versions}
    if not numbers:
        return []
    return [n for n in range(min(numbers), max(numbers) + 1) if n not in numbers]


def verify(versions: Sequence[VersionMeta], *, raw_dir: Path | None = None) -> list[str]:
    """Check the index offline. Returns the problems found; empty means it is sound.

    What must hold, per instrument:

    1. labels are unique and parseable;
    2. version numbers strictly increase (gaps are fine — see `missing_numbers`);
    3. commencement dates strictly increase, so exactly one version is in force on any day;
    4. `effective_to[n] == effective_from[n+1]`, and only the last version is open-ended;
    5. the pinned dates hold: RTA v098 = 2021-03-29, v111 = 2025-11-25;
    6. if `raw_dir` is given, every file exists and its sha256 matches.

    Deliberately *not* checked: contiguous numbering. The real index is 010-114 with 17
    numbers missing and one lettered version, so a contiguity check would fail on correct
    data.
    """
    problems: list[str] = []
    for act_id, group in by_instrument(versions).items():
        problems.extend(_check_labels(act_id, group))
        problems.extend(_check_ordering(act_id, group))
        problems.extend(_check_pinned(act_id, group))
    if raw_dir is not None:
        problems.extend(verify_files(versions, raw_dir))
    return problems


def _check_labels(act_id: str, group: Sequence[VersionMeta]) -> list[str]:
    """Labels parse, and no version appears twice."""
    problems: list[str] = []
    seen: set[str] = set()
    for version in group:
        if not LABEL_RE.match(version.version_label):
            problems.append(f"{act_id}: unparsable version label {version.version_label!r}")
        if version.version_label in seen:
            problems.append(f"{act_id}: duplicate version {version.version_label}")
        seen.add(version.version_label)
    return problems


def _check_ordering(act_id: str, group: Sequence[VersionMeta]) -> list[str]:
    """Versions and dates increase, and the intervals tile the timeline without a gap."""
    problems: list[str] = []
    for earlier, later in itertools.pairwise(group):
        if later.sort_key <= earlier.sort_key:
            problems.append(
                f"{act_id}: versions out of order: "
                f"{earlier.version_label} then {later.version_label}"
            )
        if later.effective_from <= earlier.effective_from:
            problems.append(
                f"{act_id}: v{later.version_label} commences {later.effective_from}, "
                f"not after v{earlier.version_label} ({earlier.effective_from})"
            )
        if earlier.effective_to != later.effective_from:
            problems.append(
                f"{act_id}: v{earlier.version_label} ends {earlier.effective_to}, "
                f"but v{later.version_label} starts {later.effective_from}"
            )
    problems.extend(
        f"{act_id}: v{version.version_label} is open-ended but not last"
        for version in group[:-1]
        if version.effective_to is None
    )
    if group and group[-1].effective_to is not None:
        problems.append(
            f"{act_id}: the last version v{group[-1].version_label} should be open-ended"
        )
    return problems


def _check_pinned(act_id: str, group: Sequence[VersionMeta]) -> list[str]:
    """The commencement dates the rule pack is anchored on still hold."""
    problems: list[str] = []
    seen = {v.version_label: v for v in group}
    latest = max((v.effective_from for v in group), default=None)
    for label, expected in PINNED.get(act_id, {}).items():
        match = seen.get(label)
        if match is None:
            # Only a complaint if the index actually reaches that far: a partial ingest
            # (say --from 10, stopping in 2000) legitimately has no v098.
            if latest is not None and latest >= expected:
                problems.append(f"{act_id}: pinned version {label} is missing from the index")
        elif match.effective_from != expected:
            problems.append(
                f"{act_id}: v{label} commences {match.effective_from}, expected {expected} "
                "— the rules depend on this date; stop and raise it with the team"
            )
    return problems


def verify_files(versions: Sequence[VersionMeta], raw_dir: Path) -> list[str]:
    """Every indexed file is present and unmodified (sha256 as recorded)."""
    problems: list[str] = []
    for version in versions:
        path = raw_dir / version.filename
        if not path.is_file():
            problems.append(
                f"{version.act_id} v{version.version_label}: missing {version.filename}"
            )
            continue
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != version.sha256:
            problems.append(
                f"{version.act_id} v{version.version_label}: sha256 mismatch for "
                f"{version.filename} (file changed since it was indexed)"
            )
        if is_information_notice(path):
            problems.append(
                f"{version.act_id} v{version.version_label}: {version.filename} is an "
                "Information Notice, not the instrument (fetch the version's PDF instead)"
            )
    return problems


_TAG: Final = re.compile(r"<[^>]+>")


def is_information_notice(path: Path) -> bool:
    """True for a DOCX that is the site's "Information Notice", not the instrument (P9.3).

    For a version published only as PDF, legislation.vic.gov.au offers a DOCX that is a notice
    of what changed. Its opening text says so; the instrument's never does. Reads only the
    start of `word/document.xml`, so checking every indexed file stays cheap.
    """
    if path.suffix.lower() != ".docx":
        return False
    try:
        with zipfile.ZipFile(path) as archive, archive.open("word/document.xml") as xml:
            head = xml.read(60_000).decode("utf-8", errors="ignore")
    except (OSError, KeyError, zipfile.BadZipFile):
        return False
    return "information notice" in " ".join(_TAG.sub(" ", head).split())[:3000].lower()


def in_force_on(versions: Sequence[VersionMeta], act_id: str, on: date) -> VersionMeta | None:
    """The version of `act_id` in force on `on`, or None if the index doesn't reach back."""
    candidates = [v for v in versions if v.act_id == act_id and v.covers(on)]
    return candidates[0] if candidates else None


__all__ = [
    "PINNED",
    "VersionIndexError",
    "VersionMeta",
    "by_instrument",
    "close_intervals",
    "in_force_on",
    "is_information_notice",
    "missing_numbers",
    "read_index",
    "sort_versions",
    "verify",
    "verify_files",
    "write_index",
]
