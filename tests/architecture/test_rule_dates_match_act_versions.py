"""Rule dates match Act versions (tests.md): every rule version starts and ends on a real
commencement date from `latch/legal/data/versions.json`, so a typo'd date can't hide."""

from __future__ import annotations

import json
from datetime import date
from itertools import pairwise
from pathlib import Path

import pytest
import yaml

from latch.rules.schema import RuleSpec

ROOT = Path(__file__).resolve().parents[2]  # tests/architecture/<file> -> repo root
PACK_DIR = ROOT / "latch" / "rules" / "pack"
VERSIONS = ROOT / "latch" / "legal" / "data" / "versions.json"


def _specs() -> list[RuleSpec]:
    if not PACK_DIR.is_dir():
        return []
    return [
        RuleSpec.model_validate(yaml.safe_load(p.read_text(encoding="utf-8")))
        for p in sorted(PACK_DIR.glob("*.yaml"))
    ]


@pytest.fixture(scope="module")
def index() -> list[dict[str, object]]:
    if not VERSIONS.is_file():
        pytest.skip(f"no version index at {VERSIONS}")
    rows: list[dict[str, object]] = json.loads(VERSIONS.read_text(encoding="utf-8"))
    return rows


@pytest.fixture(scope="module")
def specs() -> list[RuleSpec]:
    found = _specs()
    if not found:
        pytest.skip("no rule pack to check; run `python -m rulegen all`")
    return found


def _commencements(index: list[dict[str, object]]) -> set[date]:
    return {date.fromisoformat(str(row["effective_from"])) for row in index}


def _by_label(index: list[dict[str, object]]) -> dict[tuple[str, str], dict[str, object]]:
    """Keyed by (act_id, version **label**)."""
    return {(str(r["act_id"]), str(r["version_label"])): r for r in index}


def _in_force_on(index: list[dict[str, object]], act_id: str, on: date) -> dict[str, object] | None:
    candidates = [
        r
        for r in index
        if r["act_id"] == act_id and date.fromisoformat(str(r["effective_from"])) <= on
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda r: date.fromisoformat(str(r["effective_from"])))


def test_the_pack_has_at_least_one_rule(specs):
    assert specs


def test_every_effective_from_is_a_real_commencement_date(specs, index):
    """A version may also start on the first day of its rule's in-force window when the law
    backdates it (RTA s 535: Part 16 "is taken always to have had effect on and after 29 March
    2020", inserted 25 April 2020) - accepted only when the rule's own evidence records that
    window and one of its grounding passages spells the date out."""
    known = _commencements(index)
    bad = [
        f"{s.id}.v{s.version}: {s.effective_from}"
        for s in specs
        if s.effective_from not in known and not _stated_in_evidence(s, s.effective_from)
    ]
    assert not bad, f"effective_from is not a commencement date of any listed instrument: {bad}"


def test_every_effective_to_is_a_real_commencement_date(specs, index):
    """A version may also end where a displaced period begins (D21): a date the law states in
    words rather than by commencing a version (RTA s 535: Part 16 "is taken always to have had
    effect on and after 29 March 2020"). That is accepted only when the rule's own evidence
    records the window and one of its grounding passages spells the date out."""
    known = _commencements(index)
    bad = [
        f"{s.id}.v{s.version}: {s.effective_to}"
        for s in specs
        if s.effective_to is not None
        and s.effective_to not in known
        and not _stated_in_evidence(s, s.effective_to)
    ]
    assert not bad, f"effective_to is not a commencement date of any listed instrument: {bad}"


_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip


def _stated_in_evidence(spec: RuleSpec, when: date) -> bool:
    """True if the evidence records a displaced period, or the rule's in-force window, starting
    on `when` whose grounding passage prints that date ("29 March 2020")."""
    if spec.evidence is None:
        return False
    evidence = json.loads((ROOT / spec.evidence).read_text(encoding="utf-8"))
    words = f"{when.day} {_MONTHS[when.month - 1]} {when.year}"
    resolved = evidence.get("resolutions") or {}
    windows = [*resolved.get("displaced_periods", []), *filter(None, [resolved.get("in_force")])]
    for window in windows:
        if window.get("from") != when.isoformat():
            continue
        if any(words in " ".join(g["text"].split()) for g in window.get("grounding", [])):
            return True
    return False


def test_every_boundary_commenced_on_the_day_its_rule_version_starts(specs, index):
    """The boundary is the whole justification for the rule version's start date."""
    by_label = _by_label(index)
    problems = []
    for spec in specs:
        if spec.boundary is None:
            continue
        # The pack writes the boundary's numeric version_no; find it by label, allowing for a
        # lettered label whose digits match (079A -> 79).
        matches = [
            row
            for (act_id, label), row in by_label.items()
            if act_id == spec.boundary.act_id
            and int("".join(c for c in label if c.isdigit()) or 0) == spec.boundary.version_no
        ]
        if not matches:
            problems.append(
                f"{spec.id}.v{spec.version}: boundary {spec.boundary.act_id} "
                f"v{spec.boundary.version_no} is not in the version index"
            )
            continue
        if not any(
            date.fromisoformat(str(row["effective_from"])) == spec.effective_from for row in matches
        ):
            commenced = sorted(str(row["effective_from"]) for row in matches)
            problems.append(
                f"{spec.id}.v{spec.version}: starts {spec.effective_from} but boundary "
                f"{spec.boundary.act_id} v{spec.boundary.version_no} commenced {commenced}"
            )
    assert not problems, problems


def test_act_version_is_the_rta_version_in_force_at_effective_from(specs, index):
    problems = []
    for spec in specs:
        row = _in_force_on(index, "rta1997vic", spec.effective_from)
        if row is None:
            problems.append(
                f"{spec.id}.v{spec.version}: "
                f"no rta1997vic version in force on {spec.effective_from}"
            )
            continue
        expected = int("".join(c for c in str(row["version_label"]) if c.isdigit()) or 0)
        if spec.act_version != expected:
            problems.append(
                f"{spec.id}.v{spec.version}: act_version is {spec.act_version}, but the Act "
                f"version in force on {spec.effective_from} is {expected}"
            )
    assert not problems, problems


def test_every_constants_source_names_a_version_that_exists(specs, index):
    """A value's `source` is where a reviewer goes to read the text. A dangling one is useless."""
    by_label = _by_label(index)
    numeric = {
        (act_id, int("".join(c for c in label if c.isdigit()) or 0)) for act_id, label in by_label
    }
    problems = [
        f"{spec.id}.v{spec.version}.constants.{name}: "
        f"{value.source.act_id} v{value.source.version_no} is not in the version index"
        for spec in specs
        for name, value in spec.constants.items()
        if value.source is not None
        and (value.source.act_id, value.source.version_no) not in numeric
    ]
    assert not problems, problems


def test_versions_of_one_rule_do_not_overlap(specs):
    by_id: dict[str, list[RuleSpec]] = {}
    for spec in specs:
        by_id.setdefault(spec.id, []).append(spec)
    problems = []
    for rule_id, group in sorted(by_id.items()):
        group.sort(key=lambda s: s.effective_from)
        for earlier, later in pairwise(group):
            if earlier.effective_to is None or earlier.effective_to > later.effective_from:
                problems.append(
                    f"{rule_id}: v{earlier.version} ends {earlier.effective_to} but "
                    f"v{later.version} starts {later.effective_from}"
                )
    assert not problems, problems
