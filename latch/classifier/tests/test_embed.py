"""Embeddings + LR with a fake encoder (needs scikit-learn, skipped without it)."""

from pathlib import Path
from uuid import UUID

import pytest

from latch import classifier
from latch.classifier import embed
from latch.classifier.dataset import ClauseRecord
from latch.config import Settings
from latch.config.classifier import ClassifierSettings
from latch.contracts import Clause, ClauseCategory, ClauseLabel, Risk

pytest.importorskip("sklearn")

WORDS = ("bond", "fee", "enter", "smoke", "rent", "repair", "leave")


class FakeEncoder:
    """One dimension per keyword, plus a constant: separable on purpose."""

    name = "fake/encoder"

    def encode(self, texts: list[str]) -> list[list[float]]:
        return [[float(w in t.lower()) for w in WORDS] + [1.0] for t in texts]


def _record(i: int, text: str, category: str, risk: str) -> ClauseRecord:
    return ClauseRecord(
        id=f"t-{i:03d}", text=text, category=ClauseCategory(category), risk=Risk(risk),
        era="from_2021_03_29", source="public", author="TM", human_verified=True,
    )  # fmt: skip


def _training() -> list[ClauseRecord]:
    rows = []
    for i in range(10):
        rows.append(_record(i, f"The bond is lodged with the authority {i}.", "bond", "ok"))
        rows.append(_record(20 + i, f"A fee of ${i}0 is charged monthly.", "fees", "review"))
        rows.append(_record(40 + i, f"No smoke inside the room {i}.", "other", "ok"))
    return rows


def test_fit_and_classify_follow_the_contract() -> None:
    encoder = FakeEncoder()
    model = embed.fit(_training(), encoder)  # type: ignore[arg-type]  # duck-typed encoder
    assert 0 <= model.threshold <= 1 and model.trained_on == 30
    clf = embed.EmbedClassifier(model, encoder)  # type: ignore[arg-type]
    clauses = [
        Clause(clause_id="a", document_id=UUID(int=0), ordinal=0, text="The bond is lodged."),
        Clause(clause_id="b", document_id=UUID(int=0), ordinal=1, text="An extra fee applies."),
    ]
    labels = clf.classify(clauses)
    assert [lb.category for lb in labels] == [ClauseCategory.BOND, ClauseCategory.FEES]
    assert labels[1].risk_score > labels[0].risk_score
    for label in labels:
        ClauseLabel.model_validate(label.model_dump())
        assert abs(sum(label.category_scores.values()) - 1) < 1e-6
        assert label.model_id == "embed-encoder+lr@n30"


def test_save_and_load_check_the_sha(tmp_path: Path) -> None:
    model = embed.fit(_training(), FakeEncoder())  # type: ignore[arg-type]
    path = tmp_path / "model.joblib"
    sha = embed.save(model, path)
    assert embed.load(path, sha).threshold == model.threshold
    with pytest.raises(ValueError, match="checksum"):
        embed.load(path, "0" * 64)


def test_factory_loads_a_pinned_artefact(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "model.joblib"
    sha = embed.save(embed.fit(_training(), FakeEncoder()), path)  # type: ignore[arg-type]
    monkeypatch.setattr(embed, "Encoder", lambda _name: FakeEncoder())
    settings = Settings(
        classifier=ClassifierSettings(mode="embed", artefact_uri=str(path), artefact_sha256=sha)
    )
    built = classifier.build_classifier(settings)
    assert isinstance(built, embed.EmbedClassifier) and built.IS_STUB is False


def test_train_file_has_ai_drafts_only_and_no_test_overlap() -> None:
    """Training rows are LLM drafts awaiting a person, and none repeats a test clause."""
    from latch.classifier.compare_zero_shot import load_filled  # noqa: PLC0415

    data = Path(classifier.__file__).parent / "data" / "public"
    train, _ = load_filled(data / "train-clauses.jsonl", include_ai_labels=True)
    tests, _ = load_filled(data / "test-clauses.jsonl", include_ai_labels=True)
    assert len(train) >= 150
    assert all(r.author == "llm-draft" and not r.human_verified for r in train)
    assert not {r.text for r in train} & {r.text for r in tests}
