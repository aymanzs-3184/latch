"""Fine-tuning plumbing with a tiny random BERT built in the test (no download, seconds)."""

from pathlib import Path
from uuid import UUID

import pytest

from latch.classifier.dataset import ClauseRecord
from latch.contracts import Clause, ClauseCategory, ClauseLabel, Risk

torch = pytest.importorskip("torch")
transformers = pytest.importorskip("transformers")

from latch.classifier import finetune  # noqa: E402 — needs torch

WORDS = ["bond", "fee", "enter", "smoke", "rent", "repair", "leave", "the", "is", "a", "of"]


@pytest.fixture(scope="module")
def tiny_backbone(tmp_path_factory: pytest.TempPathFactory) -> str:
    """A 2-layer, 32-wide BERT with a 20-word vocabulary, saved like a real model."""
    out = tmp_path_factory.mktemp("tiny-bert")
    vocab = out / "vocab.txt"
    vocab.write_text("\n".join(["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]", *WORDS]), "utf-8")
    transformers.BertTokenizerFast(vocab_file=str(vocab)).save_pretrained(out)
    config = transformers.BertConfig(
        vocab_size=len(WORDS) + 5,
        hidden_size=32,
        num_hidden_layers=2,
        num_attention_heads=2,
        intermediate_size=64,
        max_position_embeddings=64,
    )
    torch.manual_seed(0)
    transformers.BertModel(config).save_pretrained(out)
    return str(out)


def _record(i: int, text: str, category: str, risk: str) -> ClauseRecord:
    return ClauseRecord(
        id=f"t-{i:03d}", text=text, category=ClauseCategory(category), risk=Risk(risk),
        era="from_2021_03_29", source="public", author="TM", human_verified=True,
    )  # fmt: skip


def _rows(offset: int) -> list[ClauseRecord]:
    rows = []
    for i in range(6):
        rows.append(_record(offset + i, "the bond is a bond", "bond", "ok"))
        rows.append(_record(offset + 10 + i, "a fee of the fee", "fees", "review"))
        rows.append(_record(offset + 20 + i, "smoke is the smoke", "other", "ok"))
    return rows


def test_train_save_and_classify(tiny_backbone: str, tmp_path: Path) -> None:
    result = finetune.train(_rows(0), _rows(100), seed=13, backbone=tiny_backbone)
    assert 1 <= result.best_epoch <= finetune.EPOCHS
    assert 0 <= result.threshold <= 1
    sha = finetune.save(result, tmp_path / "bundle", seed=13, data_sha="x" * 64)

    clf = finetune.FinetunedClassifier(tmp_path / "bundle", sha)
    clauses = [
        Clause(clause_id="a", document_id=UUID(int=0), ordinal=0, text="the bond"),
        Clause(clause_id="b", document_id=UUID(int=0), ordinal=1, text="a fee"),
    ]
    labels = clf.classify(clauses)
    assert [lb.clause_id for lb in labels] == ["a", "b"]
    for label in labels:
        ClauseLabel.model_validate(label.model_dump())
        assert abs(sum(label.category_scores.values()) - 1) < 1e-5
        assert label.model_id.startswith("ft-") and "-s13@" in label.model_id


def test_a_wrong_sha_refuses_to_load(tiny_backbone: str, tmp_path: Path) -> None:
    result = finetune.train(_rows(0), _rows(100), seed=13, backbone=tiny_backbone)
    finetune.save(result, tmp_path / "bundle", seed=13, data_sha="x" * 64)
    with pytest.raises(ValueError, match="checksum"):
        finetune.FinetunedClassifier(tmp_path / "bundle", "0" * 64)
