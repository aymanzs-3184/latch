"""Synthetic unit fixtures only; no rows here establish human model performance."""

import hashlib
import json
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from latch.classifier.dataset import (
    ClauseRecord,
    PreparedData,
    audit,
    augment_train,
    data_sha,
    load_records,
    near_duplicate,
    normalise,
    prepare,
    split_for,
    write_records,
)
from latch.contracts import ClauseCategory, Era, Risk


def record(id: str = "fixture", **overrides: object) -> ClauseRecord:
    fields = {
        "id": id,
        "text": "A separate administration charge is payable each month.",
        "category": "fees",
        "risk": "review",
        "era": "from_2021_03_29",
        "source": "handwritten",
        "author": "unit-fixture",
        "human_verified": True,
    }
    return ClauseRecord.model_validate(fields | overrides)


def id_in_split(name: str) -> str:
    return next(str(i) for i in range(1000) if split_for(record(str(i))) == name)


def test_labels_match_contract():
    labels = yaml.safe_load((Path(__file__).parents[1] / "labels.yaml").read_text(encoding="utf-8"))
    assert set(labels["categories"]) == {c.value for c in ClauseCategory}
    assert set(labels["risk"]) == {risk.value for risk in Risk}


def test_normalisation_and_near_duplicate_detection():
    assert normalise("\uff21gent  \nwill\tarrange access.") == "Agent will arrange access."
    assert near_duplicate("Agent will arrange access.", "AGENT  will arrange access.")
    assert near_duplicate("a", "\uff21")
    assert not near_duplicate("The garden is included.", "Every repair is charged to the renter.")


def test_synthetic_never_in_heldout_and_duplicate_train_text_removed():
    heldout = record(id_in_split("test"))
    synthetic = record("synthetic-copy", source="synthetic")
    train = record(id_in_split("train"), text=heldout.text + " ")
    data = prepare([synthetic, train, heldout])
    assert data.test == [heldout]
    assert data.train == []
    assert sorted(data.duplicate_ids) == sorted([synthetic.id, train.id])


def test_pending_human_annotations_do_not_enter_evaluation():
    human = record(id_in_split("val"), human_verified=False)
    synthetic = record("s", source="synthetic", human_verified=False)
    data = prepare([human, synthetic])
    assert data.val == data.test == []
    assert data.pending_ids == [human.id]
    assert data.train == [synthetic]


def test_split_is_stable_when_new_rows_arrive():
    before = [record(str(i), text=hashlib.sha256(str(i).encode()).hexdigest()) for i in range(20)]
    extended = [*before, record("new", text="A completely unrelated garden and car parking term.")]
    first, second = prepare(before), prepare(extended)
    for name in ("train", "val", "test"):
        assert {r.id for r in getattr(first, name)} <= {r.id for r in getattr(second, name)}


def test_input_order_does_not_change_split_or_data_hash():
    rows = [record("one"), record("two", text="Access to the garden is shared with neighbours.")]
    assert prepare(rows) == prepare(rows[::-1])
    assert data_sha(rows) == data_sha(rows[::-1])
    with pytest.raises(ValueError, match="unique"):
        prepare([rows[0], rows[0]])


def test_train_augmentation_keeps_heldout_frozen():
    data = PreparedData(
        train=[record("train")],
        val=[record("val", text="A parking permit is included.")],
        test=[],
        pending_ids=[],
        duplicate_ids=[],
    )
    augmented = augment_train(data, lambda text, era: "TENANT " + text, Era.PRE_2021)
    assert augmented.val == data.val and augmented.test == data.test
    assert len(augmented.train) == 2 and augmented.train[-1].source == "synthetic"
    assert not augmented.train[-1].human_verified
    no_leak = augment_train(data, lambda text, era: data.val[0].text, Era.PRE_2021)
    assert no_leak.train == data.train


def test_consent_and_independent_second_annotation_required():
    with pytest.raises(ValidationError, match="consent"):
        record(source="organic")
    with pytest.raises(ValidationError, match="independent"):
        record(secondary_author="unit-fixture", secondary_category="fees", secondary_risk="review")
    with pytest.raises(ValidationError, match="independent"):
        record(secondary_author="another-person")


def test_utf8_roundtrip_and_errors_do_not_echo_private_text(tmp_path):
    path = tmp_path / "records.jsonl"
    rows = [record(notes="UTF-8 fixture: café; not human training data")]
    write_records(path, rows)
    assert load_records(path) == rows
    path.write_text(json.dumps({"text": "PRIVATE-EXAMPLE"}), encoding="utf-8")
    with pytest.raises(ValueError, match="line 1") as error:
        load_records(path)
    assert "PRIVATE-EXAMPLE" not in str(error.value)


def test_empty_audit_cannot_be_reported_as_training_ready():
    result = audit(prepare([]))
    assert result["status"] == "needs_human_data"
    assert result["double_annotated"] == 0


def test_audit_detects_a_missing_category_risk_stratum_in_validation():
    pairs = [
        record(f"{category}-{risk}", category=category.value, risk=risk.value)
        for category in ClauseCategory
        for risk in Risk
    ]
    val = [r for r in pairs if not (r.category == ClauseCategory.BOND and r.risk == Risk.REVIEW)]
    data = PreparedData(train=pairs, val=val, test=pairs, pending_ids=[], duplicate_ids=[])
    issues = audit(data)["issues"]
    assert isinstance(issues, list)
    assert "val: requires both risk labels in each category" in issues
