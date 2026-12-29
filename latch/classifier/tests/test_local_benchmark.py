"""Benchmark controls: reference metrics, duplicate exclusion and frozen test protection."""

import hashlib
import json
from pathlib import Path

import pytest

from latch.classifier.dataset import ClauseRecord
from latch.classifier.keywords import KeywordClassifier
from latch.classifier.local_benchmark import audit_training, summarise, verify_frozen, wilson
from latch.contracts import ClauseCategory, ClauseLabel, Risk


def _record(identifier: str, text: str, risk: Risk = Risk.OK) -> ClauseRecord:
    return ClauseRecord(
        id=identifier,
        text=text,
        category=ClauseCategory.BOND,
        risk=risk,
        era="pre_2021",
        source="public",
        author="Tester",
        human_verified=True,
    )


def test_training_audit_excludes_public_text_even_with_different_id():
    public = [_record("public-a", "Deposit must be lodged in the named authority.")]
    training = [
        _record("train-a", public[0].text),
        _record("train-b", "Repair the broken window after a storm."),
    ]
    kept, audit = audit_training(training, public)
    assert [r.id for r in kept] == ["train-b"]
    assert audit["training_excluded_ids"] == ["train-a"]


def test_public_near_duplicates_across_split_are_rejected():
    public = [_record(f"p-{i}", "The exact same lease condition.") for i in range(4)]
    with pytest.raises(ValueError, match="development/test"):
        audit_training([_record("train", "An unrelated obligation.")], public)


def test_wilson_reference_values_and_no_observations():
    interval = wilson(0, 20)
    assert interval is not None
    low, high = interval
    assert low == pytest.approx(0, abs=1e-12)
    assert high == pytest.approx(0.161125, abs=1e-6)
    full_interval = wilson(20, 20)
    assert full_interval is not None
    assert full_interval[0] == pytest.approx(0.838875, abs=1e-6)
    assert wilson(0, 0) is None
    with pytest.raises(ValueError):
        wilson(3, 2)


def test_summary_reports_false_flags_and_missed_reviews():
    rows = [_record("a", "First clause", Risk.REVIEW), _record("b", "Second clause")]
    labels = [
        ClauseLabel(
            clause_id=r.id,
            category=ClauseCategory.BOND,
            risk=Risk.OK if i == 0 else Risk.REVIEW,
            category_scores={ClauseCategory.BOND: 1.0},
            risk_score=0.2 if i == 0 else 0.8,
            model_id="test",
        )
        for i, r in enumerate(rows)
    ]
    result = summarise(rows, labels, 0.5)
    assert result["category_accuracy"] == 1
    assert result["risk_counts"] == {"tp": 0, "fp": 1, "fn": 1, "tn": 0}
    assert result["risk"]["false_flag_rate"] == 1 and result["risk"]["recall"] == 0
    with pytest.raises(ValueError, match="IDs"):
        summarise(rows, list(reversed(labels)), 0.5)


def _frozen(tmp_path: Path) -> None:
    (tmp_path / "onnx").mkdir()
    files = {
        "public.jsonl": "public_file_sha256",
        "training.jsonl": "training_file_sha256",
        "model.joblib": "joblib_sha256",
        "onnx/manifest.json": "bundle_sha256",
    }
    state = {"keyword_model_id": KeywordClassifier().model_id}
    for name, key in files.items():
        payload = name.encode()
        (tmp_path / name).write_bytes(payload)
        state[key] = hashlib.sha256(payload).hexdigest()
    (tmp_path / "frozen.json").write_text(json.dumps(state), "utf-8")


def test_changed_reference_labels_block_scoring(tmp_path):
    _frozen(tmp_path)
    verify_frozen(tmp_path)
    (tmp_path / "public.jsonl").write_text("changed labels", "utf-8")
    with pytest.raises(ValueError, match="checksum"):
        verify_frozen(tmp_path)


def test_already_started_test_is_not_automatically_scored_again(tmp_path):
    _frozen(tmp_path)
    (tmp_path / "test-started.json").write_text("{}", "utf-8")
    with pytest.raises(ValueError, match="already started"):
        verify_frozen(tmp_path)
