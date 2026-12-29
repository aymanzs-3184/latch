"""Zero-shot clause classifier: a pretrained NLI model, no training data.

An NLI (natural language inference) model answers "does sentence A imply sentence B?".
Each clause is A; the plain statements in `nli_statements.yaml` are B. The category is the one
whose statement the clause implies most strongly; the clause is `review` when it implies any
"worth asking about" statement strongly enough. The model is `cross-encoder/nli-deberta-v3-base`
(already used by rulegen's V10), run locally.

`review` is still only a question for the renter, never a legal finding (ANNOTATION.md).

`HybridClassifier` takes the keyword tagger's category when a topic keyword matched (it was far
better at topics on real clauses), NLI's otherwise, and flags a clause when either flags it.
"""

import hashlib
import importlib
import math
from collections.abc import Sequence
from pathlib import Path
from typing import ClassVar, Final, Protocol

import yaml

from latch.contracts import Clause, ClauseCategory, ClauseLabel, Risk

from .dataset import normalise
from .keywords import KeywordClassifier

STATEMENTS_PATH: Final = Path(__file__).resolve().parent / "nli_statements.yaml"
DEFAULT_MODEL: Final = "cross-encoder/nli-deberta-v3-base"
DEFAULT_THRESHOLD: Final = 0.9  # chosen on the dev half of the real test clauses
BATCH_SIZE: Final = 32


class EntailmentScorer(Protocol):
    """P(premise implies hypothesis) for each pair, in order."""

    def entailment(self, pairs: Sequence[tuple[str, str]]) -> list[float]: ...


class CrossEncoderScorer:  # pragma: no cover — needs sentence-transformers and the weights
    """A local cross-encoder NLI model via sentence-transformers (imported only when used)."""

    def __init__(self, model: str = DEFAULT_MODEL) -> None:
        st = importlib.import_module("sentence_transformers")
        self._encoder = st.CrossEncoder(model)
        # Find the entailment column by name; label order differs between NLI models.
        labels = self._encoder.model.config.id2label
        self._column = next(i for i, name in labels.items() if name.lower() == "entailment")

    def entailment(self, pairs: Sequence[tuple[str, str]]) -> list[float]:
        logits = self._encoder.predict(list(pairs), batch_size=BATCH_SIZE)
        out = []
        for row in logits:
            values = [float(x) for x in row]
            # Softmax, then keep the entailment probability.
            peak = max(values)
            exps = [math.exp(v - peak) for v in values]
            out.append(exps[self._column] / sum(exps))
        return out


class Statements:
    """The category and review statements, loaded from YAML."""

    def __init__(self, path: Path = STATEMENTS_PATH) -> None:
        raw = path.read_bytes()
        data = yaml.safe_load(raw)
        self.category: dict[ClauseCategory, list[str]] = {
            ClauseCategory(name): list(texts) for name, texts in data["category"].items()
        }
        self.review: list[str] = list(data["review"])
        self.sha256 = hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
        if set(self.category) != set(ClauseCategory):
            raise ValueError("nli_statements.yaml must list every clause category")


class NliClassifier:
    """Zero-shot ClauseClassifier. Deterministic for a fixed model and statements file."""

    IS_STUB: ClassVar[bool] = False

    def __init__(
        self,
        scorer: EntailmentScorer,
        *,
        model_name: str = DEFAULT_MODEL,
        threshold: float = DEFAULT_THRESHOLD,
        statements: Statements | None = None,
    ) -> None:
        if not math.isfinite(threshold) or not 0 <= threshold <= 1:
            raise ValueError("review threshold must be in [0,1]")
        self.scorer = scorer
        self.threshold = threshold
        self.statements = statements or Statements()
        short_name = model_name.rsplit("/", maxsplit=1)[-1]
        self.model_id = f"nli-{short_name}@{self.statements.sha256[:12]}"

    def scores(self, text: str) -> tuple[dict[ClauseCategory, float], float]:
        """(category scores summing to 1, P(review)) for one clause."""
        [result] = self._score_many([text])
        return result

    def _score_many(self, texts: Sequence[str]) -> list[tuple[dict[ClauseCategory, float], float]]:
        # Every (clause, statement) pair goes to the model in one batch.
        pairs: list[tuple[str, str]] = []
        for text in texts:
            for statements in self.statements.category.values():
                pairs.extend((text, s) for s in statements)
            pairs.extend((text, s) for s in self.statements.review)
        probs = iter(self.scorer.entailment(pairs))

        results = []
        for _ in texts:
            # Best statement per category, then normalise so the scores sum to 1.
            best: dict[ClauseCategory, float] = {}
            for category, statements in self.statements.category.items():
                best[category] = max(next(probs) for _ in statements)
            total = sum(best.values())
            if total > 0:
                category_scores = {c: best[c] / total for c in ClauseCategory}
            else:
                category_scores = {
                    c: (1.0 if c is ClauseCategory.OTHER else 0.0) for c in ClauseCategory
                }
            review = max(next(probs) for _ in self.statements.review)
            results.append((category_scores, min(max(review, 0.0), 1.0)))
        return results

    def classify(self, clauses: Sequence[Clause]) -> list[ClauseLabel]:
        """One label per clause, in input order."""
        if not clauses:
            return []
        texts = [normalise(clause.text) for clause in clauses]
        labels = []
        for clause, (category_scores, review) in zip(clauses, self._score_many(texts), strict=True):
            labels.append(
                ClauseLabel(
                    clause_id=clause.clause_id,
                    category=max(ClauseCategory, key=lambda c: category_scores[c]),
                    risk=Risk.REVIEW if review >= self.threshold else Risk.OK,
                    category_scores=category_scores,
                    risk_score=review,
                    model_id=self.model_id,
                )
            )
        return labels


class HybridClassifier:
    """Keyword category if a topic word matched, else NLI's; `review` if either flags it."""

    IS_STUB: ClassVar[bool] = False

    def __init__(self, nli: NliClassifier, keywords: KeywordClassifier | None = None) -> None:
        self.nli = nli
        self.keywords = keywords or KeywordClassifier()
        self.model_id = f"hybrid({nli.model_id}+{self.keywords.model_id})"

    def classify(self, clauses: Sequence[Clause]) -> list[ClauseLabel]:
        """One label per clause, in input order."""
        out = []
        for from_nli, from_keywords in zip(
            self.nli.classify(clauses), self.keywords.classify(clauses), strict=True
        ):
            flagged = Risk.REVIEW in (from_nli.risk, from_keywords.risk)
            # No topic keyword matched -> the tagger says "other" with certainty; ask NLI.
            no_topic_word = from_keywords.category_scores[ClauseCategory.OTHER] == 1.0
            chosen = from_nli if no_topic_word else from_keywords
            out.append(
                from_nli.model_copy(
                    update={
                        "category": chosen.category,
                        "category_scores": chosen.category_scores,
                        "risk": Risk.REVIEW if flagged else Risk.OK,
                        "risk_score": max(from_nli.risk_score, from_keywords.risk_score),
                        "model_id": self.model_id,
                    }
                )
            )
        return out
