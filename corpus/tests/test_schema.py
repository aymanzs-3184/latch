"""Validation tests for the corpus manifest."""

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from corpus.schema import ManifestCase


@pytest.fixture
def example() -> dict[str, Any]:
    """A fictional lease record used only for schema tests."""
    return {
        "case_id": "syn-000001-clean",
        "base_id": "syn-000001",
        "source": "synthetic",
        "tier": "clean",
        "era": "from_2025_11_25",
        "seed": 7,
        "generator_version": "test-0.1",
        "template": "test-template.docx",
        "template_sha256": "a" * 64,
        "document": "syn-000001-clean.pdf",
        "document_sha256": "b" * 64,
        "content_type": "application/pdf",
        "truth_fields": {
            "rent_amount": "520.00",
            "rent_period": "week",
            "bond_amount": "2080.00",
            "agreement_date": "2026-09-01",
            "start_date": "2026-09-07",
            "end_date": None,
        },
        "truth_timeline": {},
        "field_boxes": {},
        "clauses": [],
        "expected_rules": {
            "vic.bond.maximum": {
                "outcome": "not_assessed",
                "rule_version": None,
            },
        },
        "pii": [],
    }


def test_valid_case(example: dict[str, Any]) -> None:
    case = ManifestCase.model_validate(example)

    assert case.case_id == "syn-000001-clean"
    assert case.ci_subset is False


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("rent_amount", "520"),
        ("rent_amount", "-520.00"),
        ("bond_amount", "NaN"),
        ("agreement_date", "2026-02-30"),
        ("start_date", "07/09/2026"),
        ("rent_period", "monthly"),
    ],
)
def test_invalid_truth_value(example: dict[str, Any], field: str, value: str) -> None:
    example["truth_fields"][field] = value

    with pytest.raises(ValidationError):
        ManifestCase.model_validate(example)


def test_missing_required_field(example: dict[str, Any]) -> None:
    del example["case_id"]

    with pytest.raises(ValidationError):
        ManifestCase.model_validate(example)


def test_unknown_field(example: dict[str, Any]) -> None:
    example["unexpected_field"] = "typo"

    with pytest.raises(ValidationError):
        ManifestCase.model_validate(example)


def test_invalid_tier(example: dict[str, Any]) -> None:
    example["tier"] = "unknown"

    with pytest.raises(ValidationError):
        ManifestCase.model_validate(example)


@pytest.mark.parametrize(
    ("field", "value"),
    [("tier", "scan"), ("case_id", "changed-id")],
)
def test_frozen_case(example: dict[str, Any], field: str, value: str) -> None:
    case = ManifestCase.model_validate(example)

    with pytest.raises(ValidationError, match="frozen_instance"):
        setattr(case, field, value)


def test_json_round_trip(example: dict[str, Any]) -> None:
    case = ManifestCase.model_validate(example)
    restored = ManifestCase.model_validate_json(case.model_dump_json())

    assert restored == case


def test_manifest_fixture() -> None:
    manifest = Path(__file__).parent / "fixtures" / "manifest_small.jsonl"
    lines = manifest.read_text(encoding="utf-8").splitlines()
    cases = [ManifestCase.model_validate_json(line) for line in lines if line.strip()]

    assert len(cases) == 3
    assert len({case.case_id for case in cases}) == 3
    assert {case.tier for case in cases} == {"clean", "scan", "photo"}
    assert {case.base_id for case in cases} == {"syn-000001"}
