import pytest
from pydantic import ValidationError

from latch.contracts import CORE_FIELDS, FIXTURES_DIR, ExtractedField, FieldName, LeaseExtraction

THRESHOLD = 0.85


def _load(name: str) -> LeaseExtraction:
    return LeaseExtraction.model_validate_json((FIXTURES_DIR / name).read_text(encoding="utf-8"))


def test_ok_fixture_passes_gate():
    x = _load("extraction_ok.json")
    assert x.below(THRESHOLD) == []
    # The fixture's lease states none of the lease facts, so only the six core fields remain.
    assert set(x.facts(THRESHOLD)) == {f.value for f in CORE_FIELDS}


def test_facts_excludes_low_confidence_field():
    x = _load("extraction_needs_input.json")
    assert x.below(THRESHOLD) == [FieldName.BOND_AMOUNT]
    assert "bond_amount" not in x.facts(THRESHOLD)


def test_with_answers_makes_field_pass_as_user():
    x = _load("extraction_needs_input.json").with_answers({FieldName.BOND_AMOUNT: "3500"})
    f = x.fields[FieldName.BOND_AMOUNT]
    assert f.source == "user"
    assert f.confidence == 1.0
    assert f.value == "3500.00"
    assert x.below(THRESHOLD) == []
    assert str(x.facts(THRESHOLD)["bond_amount"]) == "3500.00"


def test_with_answers_none_means_absent():
    x = _load("extraction_ok.json").with_answers({FieldName.END_DATE: None})
    assert "end_date" not in x.facts(THRESHOLD)


def test_all_six_required():
    x = _load("extraction_ok.json")
    fields = {k: v for k, v in x.fields.items() if k is not FieldName.END_DATE}
    with pytest.raises(ValidationError, match="missing fields"):
        LeaseExtraction(document_id=x.document_id, fields=fields, model_id="m", prompt_version="p")


def test_non_canonical_value_rejected():
    with pytest.raises(ValidationError, match="not canonical"):
        ExtractedField(name=FieldName.BOND_AMOUNT, value="3500", confidence=0.9, source="model")


def test_user_confidence_must_be_one():
    with pytest.raises(ValidationError, match=r"confidence 1\.0"):
        ExtractedField(name=FieldName.BOND_AMOUNT, value="3500.00", confidence=0.9, source="user")


def test_extraction_before_1_5_reads_lease_facts_as_absent():
    x = _load("extraction_ok.json")
    old = x.model_dump(mode="json")
    old["fields"] = {k: v for k, v in old["fields"].items() if k in {f.value for f in CORE_FIELDS}}
    y = LeaseExtraction.model_validate(old)
    f = y.fields[FieldName.OTHER_SECURITY_AMOUNT]
    assert (f.value, f.confidence, f.source) == (None, 1.0, "model")
    assert y.below(THRESHOLD) == []
    assert y.facts(THRESHOLD) == x.facts(THRESHOLD)


def test_lease_fact_below_threshold_goes_to_the_student():
    x = _load("extraction_ok.json")
    fields = dict(x.fields)
    fields[FieldName.INCREASE_NOTICE] = ExtractedField(
        name=FieldName.INCREASE_NOTICE, value="30 days", confidence=0.66, source="model"
    )
    y = x.model_copy(update={"fields": fields})
    assert y.below(THRESHOLD) == [FieldName.INCREASE_NOTICE]
    assert "increase_notice" not in y.facts(THRESHOLD)
    z = y.with_answers({FieldName.INCREASE_NOTICE: "30 day"})
    assert z.facts(THRESHOLD)["increase_notice"] == "30 days"
