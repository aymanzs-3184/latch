"""Enable gate (tests.md): every enabled rule in the committed pack is verified, has
matching evidence, and the pack loads in prod."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import yaml

from latch.rules.loader import PackError, load_pack
from latch.rules.schema import RuleSpec

ROOT = Path(__file__).resolve().parents[2]  # tests/architecture/<file> -> repo root
PACK_DIR = ROOT / "latch" / "rules" / "pack"


@pytest.fixture(scope="module")
def specs() -> list[tuple[Path, RuleSpec]]:
    if not PACK_DIR.is_dir() or not list(PACK_DIR.glob("*.yaml")):
        pytest.skip("no rule pack to check; run `python -m rulegen all`")
    return [
        (p, RuleSpec.model_validate(yaml.safe_load(p.read_text(encoding="utf-8"))))
        for p in sorted(PACK_DIR.glob("*.yaml"))
    ]


def _enabled(specs: list[tuple[Path, RuleSpec]]) -> list[tuple[Path, RuleSpec]]:
    return [(p, s) for p, s in specs if s.enabled]


def test_the_committed_pack_loads_in_prod(specs):
    """The one assertion that has to hold whatever the statuses are."""
    pack = load_pack(PACK_DIR, env="prod", require_certified=False, evidence_root=ROOT)
    assert pack.rules
    assert len(pack.sha) == 64


def test_the_pack_also_loads_with_require_certified(specs):
    """`require_certified=True` is a team switch (DECISIONS.md). With no rule enabled it must
    still load; with one enabled and uncertified it must refuse — which is the next test."""
    if any(s.enabled and s.certified_by is None for _p, s in specs):
        with pytest.raises(PackError, match="certified_by"):
            load_pack(PACK_DIR, env="prod", require_certified=True, evidence_root=ROOT)
    else:
        load_pack(PACK_DIR, env="prod", require_certified=True, evidence_root=ROOT)


def test_no_enabled_rule_has_a_pending_value(specs):
    problems = [
        f"{path.name}: {spec.pending_items()}"
        for path, spec in _enabled(specs)
        if spec.pending_items()
    ]
    assert not problems, problems


def test_every_enabled_rule_is_machine_verified_or_certified(specs):
    problems = [
        f"{path.name}: verification is {spec.verification()}"
        for path, spec in _enabled(specs)
        if spec.verification() not in {"machine_verified", "certified"}
    ]
    assert not problems, problems


def test_every_enabled_rule_names_an_evidence_file_that_matches_its_sha(specs):
    problems = []
    for path, spec in _enabled(specs):
        if spec.evidence is None or spec.evidence_sha256 is None:
            problems.append(f"{path.name}: enabled with no evidence")
            continue
        evidence = ROOT / spec.evidence
        if not evidence.is_file():
            problems.append(f"{path.name}: evidence file missing: {spec.evidence}")
            continue
        actual = hashlib.sha256(evidence.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        if actual != spec.evidence_sha256:
            problems.append(f"{path.name}: evidence sha256 does not match")
    assert not problems, problems


def test_every_check_in_an_enabled_rules_evidence_passed(specs):
    """The status field is a summary; the evidence is the record. They must agree."""
    problems = []
    for path, spec in _enabled(specs):
        if spec.evidence is None:
            continue
        payload = json.loads((ROOT / spec.evidence).read_text(encoding="utf-8"))
        # D19: a person's sign-off may set aside "could not check" (inconclusive), never a
        # check that failed. Without a sign-off, only passes count.
        allowed = {"passed", "not_applicable"}
        if payload.get("certification") and spec.certified_by:
            allowed.add("inconclusive")
        not_passed = [
            f"{c['check']}={c['outcome']}"
            for c in payload.get("checks", [])
            if c["outcome"] not in allowed
        ]
        if not_passed:
            problems.append(f"{path.name}: enabled but evidence records {sorted(set(not_passed))}")
        if payload.get("enabled") is not True:
            problems.append(f"{path.name}: enabled in YAML but not in its evidence file")
    assert not problems, problems


def test_every_rule_file_declares_where_it_came_from(specs):
    """Not in `tests.md`, but the pack is generated and a file that cannot say by what is not
    auditable. `rules.md`: "if a pack file is wrong, fix the generator, never the YAML"."""
    problems = [
        path.name
        for path, spec in specs
        if not spec.generated_by or "rulegen@" not in spec.generated_by
    ]
    assert not problems, f"rule files with no generator stamp: {problems}"


def test_every_disabled_rule_says_why_in_its_evidence(specs):
    """A rule that is off and does not say why is a rule nobody will ever turn on."""
    problems = []
    for path, spec in specs:
        if spec.enabled or spec.evidence is None:
            continue
        evidence = ROOT / spec.evidence
        if not evidence.is_file():
            problems.append(f"{path.name}: disabled with no evidence file")
            continue
        payload = json.loads(evidence.read_text(encoding="utf-8"))
        if not payload.get("enabled_blocked_by"):
            problems.append(f"{path.name}: disabled but its evidence gives no reason")
    assert not problems, problems
