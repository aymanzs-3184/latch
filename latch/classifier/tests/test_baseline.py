"""Tiny synthetic fit verifies plumbing, not the deliverable's model accuracy."""

from uuid import uuid4

import pytest

from latch.classifier import build_classifier
from latch.classifier.baseline import (
    BaselineClassifier,
    BaselineFit,
    fit_models,
    make_baseline,
    save_baseline,
)
from latch.classifier.dataset import ClauseRecord
from latch.classifier.train_baseline import main
from latch.config import Settings
from latch.config.classifier import ClassifierSettings
from latch.config.core import CoreSettings
from latch.contracts import Clause, ClauseCategory, ClauseId, Risk
from latch.contracts.ports import ClauseClassifier


@pytest.fixture
def toy_fit():
    category, risk = make_baseline(1), make_baseline(1)
    texts, categories, risks = [], [], []
    for label in ClauseCategory:
        for flag in Risk:
            for example in range(2):
                texts.append(
                    f"{label.value} {label.value} example {example} "
                    + (
                        "extra unrestricted obligation"
                        if flag == Risk.REVIEW
                        else "ordinary clear arrangement"
                    )
                )
                categories.append(label.value)
                risks.append(flag.value)
    category.fit(texts, categories)
    risk.fit(texts, risks)
    return BaselineFit(category, risk, 0.6, 1, 1, {}, {})


def test_real_baseline_returns_ordered_valid_contract_labels(toy_fit, tmp_path):
    artefact = tmp_path / "model.joblib"
    sha = save_baseline(artefact, toy_fit, "fixture-data-sha")
    settings = Settings(
        classifier=ClassifierSettings(
            mode="baseline", artefact_uri=str(artefact), artefact_sha256=sha
        )
    )
    model = build_classifier(settings)
    assert isinstance(model, ClauseClassifier)
    clauses = [
        Clause(
            clause_id=ClauseId(f"c{i}"),
            document_id=uuid4(),
            ordinal=i,
            text=f"{c.value} ordinary clear arrangement",
        )
        for i, c in enumerate(ClauseCategory)
    ]
    first, second = model.classify(clauses), model.classify(clauses)
    assert first == second
    assert [r.clause_id for r in first] == [c.clause_id for c in clauses]
    assert all(set(r.category_scores) == set(ClauseCategory) for r in first)
    assert all(sum(r.category_scores.values()) == pytest.approx(1) for r in first)
    assert all(r.risk in set(Risk) for r in first)
    assert model.classify([]) == []
    assert isinstance(model, BaselineClassifier) and model.threshold == 0.6


def test_bad_hash_is_rejected_before_unpickling(tmp_path):
    artefact = tmp_path / "not-pickle.joblib"
    artefact.write_bytes(b"not a pickle")
    with pytest.raises(ValueError, match="checksum"):
        BaselineClassifier.load(artefact, "wrong-sha")


def test_save_refuses_overwrite_and_baseline_cannot_be_used_in_production(toy_fit, tmp_path):
    artefact = tmp_path / "model.joblib"
    save_baseline(artefact, toy_fit, "fixture-data-sha")
    with pytest.raises(ValueError, match="already exists"):
        save_baseline(artefact, toy_fit, "different")
    with pytest.raises(ValueError, match="evaluation only"):
        build_classifier(
            Settings(core=CoreSettings(env="prod"), classifier=ClassifierSettings(mode="baseline"))
        )


def test_training_cli_refuses_empty_data_and_creates_no_fake_metrics(tmp_path, monkeypatch):
    source, output = tmp_path / "empty.jsonl", tmp_path / "run"
    source.write_text("", encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["train", "--input", str(source), "--out", str(output)])
    assert main() == 2
    assert (output / "audit.json").exists()
    assert not (output / "metrics.json").exists()
    assert not (output / "baseline.joblib").exists()


def test_grid_selection_rejects_synthetic_validation():
    rows = [
        ClauseRecord(
            id=f"{category}-{risk}",
            text=f"{category} {risk}",
            category=category,
            risk=risk,
            era="pre_2021",
            source="synthetic",
            author="unit-fixture",
        )
        for category in ClauseCategory
        for risk in Risk
    ]
    with pytest.raises(ValueError, match="human"):
        fit_models(rows, rows)


def test_grid_selection_trains_both_heads_using_validation_only():
    # Explicitly fictional human-provenance metadata tests the gate; never a dataset.
    rows = [
        ClauseRecord(
            id=f"{category}-{risk}-{i}",
            text=f"{category.value} {category.value} "
            + (
                "extra unrestricted obligation"
                if risk == Risk.REVIEW
                else "ordinary clear arrangement"
            ),
            category=category,
            risk=risk,
            era="pre_2021",
            source="handwritten",
            author="unit-fixture",
            human_verified=True,
        )
        for category in ClauseCategory
        for risk in Risk
        for i in range(2)
    ]
    fit = fit_models(rows[::2], rows[1::2])
    assert fit.category_c in (0.1, 0.3, 1, 3, 10)
    assert fit.risk_c in (0.1, 0.3, 1, 3, 10)
    assert fit.val_risk["false_flag_rate"] == 0
    assert 0 <= fit.threshold <= 1
