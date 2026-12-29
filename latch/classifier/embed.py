"""Sentence embeddings + logistic regression, trained on labelled clauses (mode=embed).

A small pretrained encoder (`all-MiniLM-L6-v2`, 384 numbers per clause) turns each clause
into a vector; two logistic regressions learn category and risk from those vectors. The
encoder is not fine-tuned, so ~250 labelled clauses are enough.

The review threshold is the plan's rule (threshold.py): the lowest threshold whose false-flag
rate is within budget, chosen on 5-fold out-of-fold predictions, never on rows a model
trained on. Heavy libraries are imported only when used.
"""

import hashlib
import importlib
import io
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar, Final, cast

from latch.contracts import Clause, ClauseCategory, ClauseLabel, Risk

from .dataset import ClauseRecord, normalise
from .threshold import choose_threshold

ENCODER: Final = "sentence-transformers/all-MiniLM-L6-v2"
FOLDS: Final = 5
SEED: Final = 13
FALSE_FLAG_BUDGET: Final = 0.02


class Encoder:  # pragma: no cover — needs sentence-transformers and the weights
    """Clause text -> unit-length embedding vectors."""

    def __init__(self, name: str = ENCODER) -> None:
        st = importlib.import_module("sentence_transformers")
        self.name = name
        self._model = st.SentenceTransformer(name)

    def encode(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = self._model.encode(list(texts), normalize_embeddings=True, batch_size=32)
        return [[float(x) for x in row] for row in vectors]


def _logistic() -> Any:  # noqa: ANN401 — sklearn is untyped
    lr = importlib.import_module("sklearn.linear_model").LogisticRegression
    return lr(C=1.0, class_weight="balanced", max_iter=2000, random_state=SEED)


@dataclass
class EmbedModel:
    """The two fitted regressions plus everything needed to use them again."""

    encoder_name: str
    category: Any
    risk: Any
    threshold: float
    trained_on: int
    training_ids: list[str] | None = None  # None for legacy bundles: independence is unknown


def fit(records: Sequence[ClauseRecord], encoder: Encoder) -> EmbedModel:
    """Fit on `records`; pick the review threshold from out-of-fold scores."""
    texts = [normalise(r.text) for r in records]
    vectors = encoder.encode(texts)
    categories = [r.category.value for r in records]
    risks = [r.risk.value for r in records]

    # Out-of-fold P(review): each row is scored by a model that never saw it.
    folds = importlib.import_module("sklearn.model_selection").StratifiedKFold(
        n_splits=FOLDS, shuffle=True, random_state=SEED
    )
    out_of_fold = [0.0] * len(records)
    for train_idx, held_idx in folds.split(vectors, risks):
        model = _logistic().fit([vectors[i] for i in train_idx], [risks[i] for i in train_idx])
        column = list(model.classes_).index(Risk.REVIEW.value)
        probs = model.predict_proba([vectors[i] for i in held_idx])
        for i, row in zip(held_idx, probs, strict=True):
            out_of_fold[i] = float(row[column])
    threshold = choose_threshold([Risk(r) for r in risks], out_of_fold, budget=FALSE_FLAG_BUDGET)

    return EmbedModel(
        encoder_name=encoder.name,
        category=_logistic().fit(vectors, categories),
        risk=_logistic().fit(vectors, risks),
        threshold=threshold,
        trained_on=len(records),
        training_ids=sorted(r.id for r in records),
    )


def save(model: EmbedModel, path: Path) -> str:
    """Write the artefact with joblib and return its sha256 (pin it in settings)."""
    joblib = importlib.import_module("joblib")
    path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(model.__dict__, path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path: Path, expected_sha: str) -> EmbedModel:
    """Load a trusted team artefact after checking its pinned sha256."""
    payload = path.read_bytes()
    if not expected_sha or hashlib.sha256(payload).hexdigest() != expected_sha:
        raise ValueError("embed artefact checksum mismatch")
    joblib = importlib.import_module("joblib")
    return EmbedModel(**cast(dict[str, Any], joblib.load(io.BytesIO(payload))))


class EmbedClassifier:
    """ClauseClassifier backed by an EmbedModel."""

    IS_STUB: ClassVar[bool] = False

    def __init__(self, model: EmbedModel, encoder: Encoder, threshold: float | None = None) -> None:
        self.model = model
        self.encoder = encoder
        self.threshold = model.threshold if threshold is None else threshold
        if not math.isfinite(self.threshold) or not 0 <= self.threshold <= 1:
            raise ValueError("review threshold must be in [0,1]")
        short = model.encoder_name.rsplit("/", maxsplit=1)[-1]
        self.model_id = f"embed-{short}+lr@n{model.trained_on}"

    def classify(self, clauses: Sequence[Clause]) -> list[ClauseLabel]:
        """One label per clause, in input order."""
        if not clauses:
            return []
        vectors = self.encoder.encode([normalise(c.text) for c in clauses])
        category_probs = self.model.category.predict_proba(vectors)
        risk_column = list(self.model.risk.classes_).index(Risk.REVIEW.value)
        risk_probs = self.model.risk.predict_proba(vectors)

        labels = []
        for clause, cat_row, risk_row in zip(clauses, category_probs, risk_probs, strict=True):
            # Categories the training data never had get probability 0.
            scores = {c: 0.0 for c in ClauseCategory}
            for name, p in zip(self.model.category.classes_, cat_row, strict=True):
                scores[ClauseCategory(str(name))] = float(p)
            review = float(risk_row[risk_column])
            labels.append(
                ClauseLabel(
                    clause_id=clause.clause_id,
                    category=max(ClauseCategory, key=lambda c: scores[c]),
                    risk=Risk.REVIEW if review >= self.threshold else Risk.OK,
                    category_scores=scores,
                    risk_score=min(max(review, 0.0), 1.0),
                    model_id=self.model_id,
                )
            )
        return labels
