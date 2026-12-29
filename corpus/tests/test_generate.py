"""Generator: the committed manifest is valid and regenerates byte for byte."""

import ast
import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from corpus import generate
from corpus.inject import load_bank
from corpus.oracle import Oracle
from corpus.schema import ManifestCase
from latch.contracts import FieldName, Outcome, PageText

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "corpus" / "manifest.jsonl"


def _committed() -> list[ManifestCase]:
    lines = MANIFEST.read_text(encoding="utf-8").splitlines()
    return [ManifestCase.model_validate_json(line) for line in lines if line.strip()]


def test_every_manifest_line_validates() -> None:
    cases = _committed()
    assert len(cases) == generate.DEFAULT_N * len(generate.ALL_TIERS)
    assert len({c.case_id for c in cases}) == len(cases)


def test_every_lease_appears_in_every_tier_clean_block_first() -> None:
    cases = _committed()
    n = generate.DEFAULT_N
    for block, tier in enumerate(generate.ALL_TIERS):
        assert {c.tier for c in cases[block * n : (block + 1) * n]} == {tier}
    by_base: dict[str, list[ManifestCase]] = {}
    for case in cases:
        by_base.setdefault(case.base_id, []).append(case)
    for base_id, tiers in by_base.items():
        assert [c.tier for c in tiers] == list(generate.ALL_TIERS), base_id
        clean = tiers[0]
        for other in tiers[1:]:  # the same lease: only the file and its geometry differ
            assert other.truth_fields == clean.truth_fields
            assert other.expected_rules == clean.expected_rules
            assert other.pii == clean.pii
            assert other.ci_subset == clean.ci_subset
            assert set(other.occluded_fields) <= {n for n, b in clean.field_boxes.items() if b}


@pytest.mark.parametrize(("index", "tier"), [(0, "scan"), (42, "photo"), (119, "scan")])
def test_regenerating_a_tier_gives_the_committed_record(
    index: int, tier: str, tmp_path: Path
) -> None:
    clean = generate.build_case(index, generate.DEFAULT_SEED, Oracle(), load_bank(), tmp_path)
    built = generate.build_tier(clean, tier, tmp_path)  # type: ignore[arg-type]  # Literal from the parametrize list
    block = generate.ALL_TIERS.index(tier)
    committed = _committed()[block * generate.DEFAULT_N + index]
    # The degraded PDF's bytes depend on the platform (OpenCV and libjpeg builds differ
    # between Windows and Linux wheels), so the committed hash only matches on the OS that
    # generated the manifest. Compare everything else, and check determinism on this OS.
    assert built.model_dump(exclude={"document_sha256"}) == committed.model_dump(
        exclude={"document_sha256"}
    )
    again = generate.build_tier(clean, tier, tmp_path)  # type: ignore[arg-type]  # same Literal
    assert again.document_sha256 == built.document_sha256


@pytest.mark.parametrize("index", [0, 1, 7, 42, 119])
def test_regenerating_a_case_gives_the_committed_record_and_bytes(
    index: int, tmp_path: Path
) -> None:
    """Same seed -> same PDF bytes, same pages.json, same manifest record."""
    case = generate.build_case(index, generate.DEFAULT_SEED, Oracle(), load_bank(), tmp_path)
    assert case == _committed()[index]
    generate.build_case(index, generate.DEFAULT_SEED, Oracle(), load_bank(), tmp_path / "again")
    for name in (case.document, case.document.replace(".pdf", ".pages.json")):
        assert (tmp_path / name).read_bytes() == (tmp_path / "again" / name).read_bytes()


def test_every_printed_field_has_a_box_and_its_text_is_in_the_text_layer(tmp_path: Path) -> None:
    case = generate.build_case(3, generate.DEFAULT_SEED, Oracle(), load_bank(), tmp_path)
    pages_json = (tmp_path / case.document.replace(".pdf", ".pages.json")).read_text("utf-8")
    pages = TypeAdapter(list[PageText]).validate_json(pages_json)
    text = "\n".join(p.text for p in pages)
    for name, value in case.truth_fields.items():
        assert (case.field_boxes[name] is None) == (value is None), name
    assert FieldName.BOND_AMOUNT in case.field_boxes
    for pii in case.pii:
        assert pii in text
    assert case.addresses  # the premises (P8.2), scored by the privacy recall test
    for address in case.addresses:
        assert address in text


def test_at_most_one_injected_breach_and_it_is_the_one_expected() -> None:
    for case in _committed():
        breaches = [r for r, e in case.expected_rules.items() if e.outcome is Outcome.BREACH]
        injected = [i["rule_id"] for i in case.injected]
        assert len(injected) <= 1
        assert breaches == injected


def test_every_rule_has_breach_and_compliant_cases() -> None:
    seen = {(r, e.outcome) for c in _committed() for r, e in c.expected_rules.items()}
    for rule_id in {r for r, _ in seen}:
        assert (rule_id, Outcome.BREACH) in seen
        # s 539 prohibits every notice in its window and has no version outside it: a lease
        # either breaches it or is not assessed, never "compliant" (D23).
        if rule_id != "vic.rent_increase.covid_suspension":
            assert (rule_id, Outcome.COMPLIANT) in seen


def test_corpus_never_imports_latch_rules() -> None:
    """The oracle must stay independent of the engine it checks (corpus.md boundaries)."""
    for path in (ROOT / "corpus").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            assert not any(n.startswith("latch.rules") for n in names), path


def test_manifest_is_plain_jsonl() -> None:
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        assert isinstance(json.loads(line), dict)
