"""The report can quote every rule version's citation, and discloses what the rules assume.

IMPLEMENTATION_PHASES P7.1 / P7.2 (docs/plans/phase-7-plan.md):

- For every rule version in the committed pack, on every day its citation's wording changes
  inside the version's window (and on its first and last day), the composer quotes the section
  from the committed snapshot instead of "Section text is unavailable".
- `latch/report/retrospective.yaml` agrees with the in-force windows rulegen grounded.
- Every `exception_outside_lease` / `narrower_case_conservative` resolution in a rule version's
  evidence has a disclosure line in the English copy.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml
from pydantic import TypeAdapter

from latch.config import Settings
from latch.contracts import (
    FIXTURES_DIR,
    Citation,
    Clause,
    ClauseLabel,
    Determination,
    LeaseExtraction,
    ReportContext,
    RuleId,
)
from latch.legal import SNAPSHOT
from latch.legal.citations import FileCitationResolver
from latch.report import build_composer
from latch.report.compose import disclosure_key, load_locale, load_retrospective

ROOT = Path(__file__).resolve().parents[2]
PACK_DIR = ROOT / "latch" / "rules" / "pack"
DISCLOSED = ("exception_outside_lease", "narrower_case_conservative")


def _pack() -> list[dict[str, object]]:
    files = sorted(PACK_DIR.glob("*.yaml"))
    if not files:
        pytest.skip("no rule pack to check; run `python -m rulegen all`")
    return [yaml.safe_load(f.read_text(encoding="utf-8")) for f in files]


def _evidence(spec: dict[str, object]) -> dict[str, object]:
    path = ROOT / str(spec["evidence"])
    if not path.is_file():
        pytest.skip(f"no evidence file {path}")
    loaded: dict[str, object] = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def _context(rule_id: str, version: int, citation: Citation, anchor: date) -> ReportContext:
    def load(name: str) -> str:
        return (FIXTURES_DIR / name).read_text(encoding="utf-8")

    d = Determination.model_validate_json(load("determination_breach.json"))
    result = d.results[0].model_copy(
        update={
            "rule_id": RuleId(rule_id),
            "rule_version": version,
            "citation": citation,
            "anchor_date": anchor,
        }
    )
    flag = d.flags[0].model_copy(update={"rule_id": RuleId(rule_id), "citation": citation})
    return ReportContext(
        determination=d.model_copy(update={"results": (result,), "flags": (flag,)}),
        clauses=tuple(TypeAdapter(list[Clause]).validate_json(load("clauses.json"))),
        labels=tuple(TypeAdapter(list[ClauseLabel]).validate_json(load("labels.json"))),
        extraction=LeaseExtraction.model_validate_json(load("extraction_ok.json")),
    )


def _probe_days(spec: dict[str, object], section_id: str) -> list[date]:
    """First and last day of the version, plus every day the cited wording changes inside it."""
    frm = spec["effective_from"]
    to = spec["effective_to"]
    assert isinstance(frm, date)
    last = (to - timedelta(days=1)) if isinstance(to, date) else date(2026, 10, 18)
    days = {frm, last}
    for line in SNAPSHOT.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        start = date.fromisoformat(row["valid_from"])
        if row["section_id"] == section_id and frm <= start <= last:
            days.add(start)
    return sorted(days)


async def test_every_rule_version_quotes_its_section_on_every_day_it_applies() -> None:
    composer = build_composer(Settings(), FileCitationResolver(SNAPSHOT))
    missing = []
    for spec in _pack():
        cite = spec["citation"]
        assert isinstance(cite, dict)
        citation = Citation(
            act_id=str(cite["act_id"]),
            section_id=str(cite["section_id"]),
            act_version=int(str(spec["act_version"])),
            verification="machine_verified",
        )
        for day in _probe_days(spec, str(cite["section_id"])):
            ctx = _context(str(spec["id"]), int(str(spec["version"])), citation, day)
            item = (await composer.compose(ctx, "en")).items[0]
            if not item.citation_excerpt:
                missing.append(f"{spec['id']} v{spec['version']} s{cite['section_id']} on {day}")
    assert not missing, missing


def test_retrospective_entries_match_grounded_in_force_windows() -> None:
    grounded = set()
    for spec in _pack():
        resolutions = _evidence(spec).get("resolutions") or {}
        assert isinstance(resolutions, dict)
        in_force = resolutions.get("in_force")
        if not in_force:
            continue
        cite = spec["citation"]
        assert isinstance(cite, dict)
        texts = " ".join(g["text"] for g in in_force["grounding"])
        grounded.add((str(cite["act_id"]), str(cite["section_id"]), in_force["from"], texts))
    for entry in load_retrospective():
        matches = [
            g
            for g in grounded
            if (g[0], g[1], g[2])
            == (entry.act_id, entry.section_id, entry.in_force_from.isoformat())
        ]
        assert matches, f"{entry} is not a grounded in-force window of any rule"
        long_date = f"{entry.in_force_from.day} {entry.in_force_from:%B %Y}"
        assert long_date in matches[0][3], "the grounding passage must print the date"
        rows = [
            json.loads(line)
            for line in SNAPSHOT.read_text(encoding="utf-8").splitlines()
            if f'"section_id": "{entry.section_id}"' in line
        ]
        assert min(date.fromisoformat(r["valid_from"]) for r in rows) == entry.text_from


def test_every_assumed_exception_has_a_disclosure() -> None:
    en = load_locale("en")
    missing = []
    for spec in _pack():
        resolutions = _evidence(spec).get("resolutions") or {}
        assert isinstance(resolutions, dict)
        if any(s.get("treatment") in DISCLOSED for s in resolutions.get("structural", [])):
            key = disclosure_key(str(spec["id"]), int(str(spec["version"])))
            if key not in en:
                missing.append(key)
    assert not missing, missing
