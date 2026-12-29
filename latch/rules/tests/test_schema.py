from typing import Any

import pytest
from pydantic import ValidationError

from latch.rules.schema import RuleSpec
from latch.rules.tests.factories import bond_rule

REG17 = {"act_id": "rtr2021vic", "section_id": "17", "version_no": 1}


def threshold(status: str, source: dict[str, Any] | None = REG17) -> dict[str, Any]:
    """A rent_threshold constant with the given status."""
    return {"rent_threshold": {"value": "900.00", "status": status, "source": source}}


def test_valid_rule_loads():
    spec = RuleSpec.model_validate(bond_rule())
    assert spec.enabled is False  # rules start disabled
    assert list(spec.compute) == ["cap"]


def test_typo_in_key_is_an_error():
    with pytest.raises(ValidationError, match="breech_when"):
        RuleSpec.model_validate(bond_rule(breech_when="x > 1"))


def test_typo_in_nested_key_is_an_error():
    bad = bond_rule(constants={"t": {"value": "1", "status": "PENDING_LEGAL_REVIEW", "note": "x"}})
    with pytest.raises(ValidationError, match="note"):
        RuleSpec.model_validate(bad)


@pytest.mark.parametrize("rule_id", ["bond.maximum", "vic.bond", "vic.Bond.max", "nsw.bond.max"])
def test_bad_rule_ids(rule_id):
    with pytest.raises(ValidationError):
        RuleSpec.model_validate(bond_rule(id=rule_id))


def test_legal_values_must_be_decimal_strings():
    bad = bond_rule(constants={"t": {"value": "nine hundred", "status": "PENDING_LEGAL_REVIEW"}})
    with pytest.raises(ValidationError, match="decimal"):
        RuleSpec.model_validate(bad)
    with pytest.raises(ValidationError, match="decimal"):
        RuleSpec.model_validate(bond_rule(tolerance="ten"))


def test_unknown_review_status_rejected():
    with pytest.raises(ValidationError):
        RuleSpec.model_validate(bond_rule(citation={"section_id": "31", "status": "ok"}))


def test_effective_to_must_be_after_from():
    with pytest.raises(ValidationError, match="effective_to"):
        RuleSpec.model_validate(bond_rule(effective_to="2021-03-29"))


def test_pending_items():
    assert RuleSpec.model_validate(bond_rule()).pending_items() == [
        "constants.rent_threshold",
        "citation",
    ]
    certified = bond_rule(
        constants=threshold("certified"),
        citation={"section_id": "31", "status": "certified"},
    )
    assert RuleSpec.model_validate(certified).pending_items() == []


def test_checked_values_need_a_source():
    with pytest.raises(ValidationError, match="needs a source"):
        RuleSpec.model_validate(bond_rule(constants=threshold("machine_verified", source=None)))
    # Pending values don't have to say where they came from yet.
    RuleSpec.model_validate(bond_rule(constants=threshold("PENDING_LEGAL_REVIEW", source=None)))


def test_rulegen_fields():
    spec = RuleSpec.model_validate(
        bond_rule(
            boundary={"act_id": "rta1997vic", "section_id": "*", "version_no": 98},
            generated_by="rulegen@abc123",
            evidence="rulegen/out/evidence/vic.bond.maximum.v1.json",
            evidence_sha256="0" * 64,
        )
    )
    assert spec.boundary is not None and spec.boundary.version_no == 98
    assert spec.citation.act_id == "rta1997vic"  # the default


@pytest.mark.parametrize(
    ("constant", "citation", "want"),
    [
        ("PENDING_LEGAL_REVIEW", "certified", "pending"),
        ("certified", "PENDING_LEGAL_REVIEW", "pending"),
        ("machine_verified", "certified", "machine_verified"),
        ("certified", "machine_verified", "machine_verified"),
        ("machine_verified", "machine_verified", "machine_verified"),
        ("certified", "certified", "certified"),
    ],
)
def test_verification_is_the_weakest_status(constant, citation, want):
    rule = bond_rule(
        constants=threshold(constant),
        citation={"section_id": "31", "status": citation},
    )
    assert RuleSpec.model_validate(rule).verification() == want


def test_verification_with_no_constants_uses_the_citation():
    rule = bond_rule(constants={}, citation={"section_id": "31", "status": "machine_verified"})
    assert RuleSpec.model_validate(rule).verification() == "machine_verified"
