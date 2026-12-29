"""TF-IDF/LR baseline: training-only dependencies are imported on demand."""

import hashlib
import importlib
import io
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Protocol, cast

from latch.contracts import Clause, ClauseCategory, ClauseLabel, Risk

from .dataset import ClauseRecord, normalise
from .metrics import category_report, risk_report
from .threshold import choose_threshold

GRID = (0.1, 0.3, 1.0, 3.0, 10.0)


class ProbabilityModel(Protocol):
    """Small interface avoids importing sklearn during the default stub startup."""

    classes_: Sequence[str]

    def fit(self, text: Sequence[str], labels: Sequence[str]) -> object: ...
    def predict(self, text: Sequence[str]) -> Sequence[str]: ...
    def predict_proba(self, text: Sequence[str]) -> Sequence[Sequence[float]]: ...


def make_baseline(c: float) -> ProbabilityModel:
    """Word 1/2-gram TF-IDF, minimum DF=2 and class-balanced logistic regression."""
    if not math.isfinite(c) or c <= 0:
        raise ValueError("C must be finite and positive")
    vectorizer = importlib.import_module("sklearn.feature_extraction.text").TfidfVectorizer
    logistic = importlib.import_module("sklearn.linear_model").LogisticRegression
    pipeline = importlib.import_module("sklearn.pipeline").Pipeline
    return cast(
        ProbabilityModel,
        pipeline(
            [
                (
                    "tfidf",
                    vectorizer(
                        ngram_range=(1, 2),
                        sublinear_tf=True,
                        min_df=2,
                        lowercase=True,
                        strip_accents="unicode",
                    ),
                ),
                ("lr", logistic(C=c, class_weight="balanced", max_iter=2000, random_state=13)),
            ]
        ),
    )


def review_scores(model: ProbabilityModel, text: Sequence[str]) -> list[float]:
    """Read P(review) by class name; never assume sklearn's column order."""
    index = list(model.classes_).index(Risk.REVIEW.value)
    return [float(row[index]) for row in model.predict_proba(text)]


@dataclass(frozen=True)
class BaselineFit:
    category: ProbabilityModel
    risk: ProbabilityModel
    threshold: float
    category_c: float
    risk_c: float
    val_category: dict[str, object]
    val_risk: dict[str, float | int | None]


def fit_models(train: Sequence[ClauseRecord], val: Sequence[ClauseRecord]) -> BaselineFit:
    """Fit on train and select C/threshold on validation; never read test rows."""
    for rows in (train, val):
        if {r.category for r in rows} != set(ClauseCategory) or {r.risk for r in rows} != set(Risk):
            raise ValueError(
                "training and validation each need all categories and both risk labels"
            )
    if any(r.source == "synthetic" or not r.human_verified for r in val):
        raise ValueError("validation must contain verified human annotations only")
    train_text, val_text = [r.text for r in train], [r.text for r in val]
    category_candidates = []
    risk_candidates = []
    gold_category, gold_risk = [r.category for r in val], [r.risk for r in val]
    for c in GRID:
        category = make_baseline(c)
        category.fit(train_text, [r.category.value for r in train])
        cat_report = category_report(
            gold_category, [ClauseCategory(str(p)) for p in category.predict(val_text)]
        )
        category_candidates.append((cat_report["macro_f1"], -c, category, dict(cat_report)))
        risk = make_baseline(c)
        risk.fit(train_text, [r.risk.value for r in train])
        scores = review_scores(risk, val_text)
        report = risk_report(gold_risk, scores, 0.5)
        if report["auprc"] is None:
            raise ValueError("validation requires positive risk support")
        risk_candidates.append((float(report["auprc"]), -c, risk, scores))
    _, category_c, category, selected_category = max(category_candidates, key=lambda row: row[:2])
    _, risk_c, risk, scores = max(risk_candidates, key=lambda row: row[:2])
    threshold = choose_threshold(gold_risk, scores)
    return BaselineFit(
        category,
        risk,
        threshold,
        -category_c,
        -risk_c,
        selected_category,
        risk_report(gold_risk, scores, threshold),
    )


def save_baseline(path: Path, fit: BaselineFit, data_sha256: str) -> str:
    """Write a local baseline evaluation artefact and return its SHA-256."""
    if path.exists():
        raise ValueError("artefact already exists")
    joblib = importlib.import_module("joblib")
    joblib.dump(
        {
            "version": 1,
            "category": fit.category,
            "risk": fit.risk,
            "threshold": fit.threshold,
            "data_sha256": data_sha256,
        },
        path,
    )
    return hashlib.sha256(path.read_bytes()).hexdigest()


class BaselineClassifier:
    """Evaluation baseline implementing ClauseClassifier; emits only ok/review."""

    IS_STUB: ClassVar[bool] = False

    def __init__(
        self, category: ProbabilityModel, risk: ProbabilityModel, threshold: float, model_id: str
    ) -> None:
        if not math.isfinite(threshold) or not 0 <= threshold <= 1:
            raise ValueError("review threshold must be in [0,1]")
        if set(category.classes_) != {c.value for c in ClauseCategory} or set(risk.classes_) != {
            r.value for r in Risk
        }:
            raise ValueError("baseline artefact labels do not match the contract")
        self.category, self.risk, self.threshold, self.model_id = (
            category,
            risk,
            threshold,
            model_id,
        )

    @classmethod
    def load(
        cls, path: Path, expected_sha: str, threshold: float | None = None
    ) -> "BaselineClassifier":
        """Verify pinned bytes before unpickling a trusted, team-produced local artefact."""
        payload = path.read_bytes()
        sha = hashlib.sha256(payload).hexdigest()
        if not expected_sha or sha != expected_sha:
            raise ValueError("baseline artefact checksum mismatch")
        joblib = importlib.import_module("joblib")
        bundle = joblib.load(io.BytesIO(payload))
        if not isinstance(bundle, dict) or bundle.get("version") != 1:
            raise ValueError("unsupported baseline artefact")
        return cls(
            cast(ProbabilityModel, bundle["category"]),
            cast(ProbabilityModel, bundle["risk"]),
            float(bundle["threshold"]) if threshold is None else threshold,
            f"tfidf-lr@{sha[:12]}",
        )

    def classify(self, clauses: Sequence[Clause]) -> list[ClauseLabel]:
        """Return labels in input order, probabilities in contract category order."""
        if not clauses:
            return []
        text = [normalise(clause.text) for clause in clauses]
        if any(not value for value in text):
            raise ValueError("cannot classify a blank clause")
        category_scores = self.category.predict_proba(text)
        scores = review_scores(self.risk, text)
        labels = []
        for clause, probabilities, score in zip(clauses, category_scores, scores, strict=True):
            mapped = {
                ClauseCategory(str(name)): float(value)
                for name, value in zip(self.category.classes_, probabilities, strict=True)
            }
            if not all(
                math.isfinite(value) and 0 <= value <= 1 for value in mapped.values()
            ) or not math.isclose(sum(mapped.values()), 1, abs_tol=1e-6):
                raise ValueError("invalid category probabilities")
            labels.append(
                ClauseLabel(
                    clause_id=clause.clause_id,
                    category=max(ClauseCategory, key=lambda name: mapped[name]),
                    risk=Risk.REVIEW if score >= self.threshold else Risk.OK,
                    category_scores=mapped,
                    risk_score=score,
                    model_id=self.model_id,
                )
            )
        return labels
