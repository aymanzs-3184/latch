"""Real Optimum export + ONNX inference with a random local BERT; no weights download."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from uuid import UUID

import pytest

from latch import classifier
from latch.classifier import embed
from latch.classifier.predict import OnnxClassifier, bundle_sha, probabilities
from latch.config import Settings
from latch.config.classifier import ClassifierSettings
from latch.contracts import Clause, ClauseCategory, ClauseLabel

np = pytest.importorskip("numpy")
pytest.importorskip("onnxruntime")
pytest.importorskip("tokenizers")


def _clauses(count: int = 2) -> list[Clause]:
    return [
        Clause(
            clause_id=str(i),
            document_id=UUID(int=0),
            ordinal=i,
            text="the bond is paid" if i % 2 else "a fee applies " * (i + 1),
        )
        for i in range(count)
    ]


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    torch = pytest.importorskip("torch")
    transformers = pytest.importorskip("transformers")
    st = pytest.importorskip("sentence_transformers")
    models = pytest.importorskip("sentence_transformers.models")
    pytest.importorskip("optimum.exporters.onnx")
    from latch.classifier.export import export_embed  # noqa: PLC0415 — training-only import
    from latch.classifier.tests.test_embed import _training  # noqa: PLC0415

    root = tmp_path_factory.mktemp("onnx-export")
    backbone = root / "bert"
    backbone.mkdir()
    words = [
        "[PAD]",
        "[UNK]",
        "[CLS]",
        "[SEP]",
        "[MASK]",
        "bond",
        "fee",
        "smoke",
        "the",
        "is",
        "a",
        "paid",
        "applies",
    ]
    (backbone / "vocab.txt").write_text("\n".join(words), "utf-8")
    transformers.BertTokenizerFast(vocab_file=str(backbone / "vocab.txt")).save_pretrained(backbone)
    torch.manual_seed(13)
    config = transformers.BertConfig(
        vocab_size=len(words),
        hidden_size=16,
        num_hidden_layers=1,
        num_attention_heads=2,
        intermediate_size=32,
        max_position_embeddings=64,
        attn_implementation="eager",
    )
    transformers.BertModel(config).save_pretrained(backbone)
    encoder = embed.Encoder.__new__(embed.Encoder)
    encoder.name = str(backbone)
    encoder._model = st.SentenceTransformer(
        modules=[
            models.Transformer(
                str(backbone), max_seq_length=64, model_args={"attn_implementation": "eager"}
            ),
            models.Pooling(16),
            models.Normalize(),
        ]
    )
    model = embed.fit(_training(), encoder)
    out = root / "bundle"
    texts = [c.text for c in _clauses(35)]
    sha = export_embed(model, encoder, out, texts)
    return out, sha, model, encoder


def test_export_and_factory_match_native_embed_over_multiple_batches(bundle):
    path, sha, model, encoder = bundle
    built = classifier.build_classifier(
        Settings(
            classifier=ClassifierSettings(mode="onnx", artefact_uri=str(path), artefact_sha256=sha)
        )
    )
    assert isinstance(built, OnnxClassifier) and not built.IS_STUB
    assert built.classify([]) == []
    clauses = _clauses(35)
    actual = built.classify(clauses)
    expected = embed.EmbedClassifier(model, encoder).classify(clauses)
    assert actual == built.classify(clauses)
    assert [x.clause_id for x in actual] == [c.clause_id for c in clauses]
    for result, native in zip(actual, expected, strict=True):
        assert result.category == native.category and result.risk == native.risk
        assert result.risk_score == pytest.approx(native.risk_score, abs=1e-3)
        assert set(result.category_scores) == set(ClauseCategory)
        assert sum(result.category_scores.values()) == pytest.approx(1)
        ClauseLabel.model_validate(result.model_dump())
    assert json.loads((path / "metadata.json").read_text())["parity"]["validation_count"] == 35
    assert OnnxClassifier(path, sha, 0).classify(clauses)[0].risk.value == "review"


@pytest.mark.parametrize("name", ["model.onnx", "tokenizer.json", "metadata.json", "manifest.json"])
def test_tampered_bundle_refuses_to_load(bundle, tmp_path, name):
    path, sha, _, _ = bundle
    target = tmp_path / "bundle"
    shutil.copytree(path, target)
    with (target / name).open("ab") as stream:
        stream.write(b"tampered")
    with pytest.raises(ValueError, match="checksum"):
        OnnxClassifier(target, sha)


def test_missing_pin_and_invalid_threshold_refuse_to_load(bundle):
    path, sha, _, _ = bundle
    with pytest.raises(ValueError, match="checksum"):
        OnnxClassifier(path, "")
    for threshold in (float("nan"), float("inf"), -0.1, 1.1):
        with pytest.raises(ValueError, match="threshold"):
            OnnxClassifier(path, sha, threshold)


def test_runtime_works_with_training_imports_blocked(bundle):
    path, sha, _, _ = bundle
    code = """
import importlib.abc, sys
class NoTraining(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'torch', 'transformers', 'sentence_transformers',
                                      'sklearn', 'optimum', 'onnx'}:
            raise AssertionError('training import in runtime: ' + fullname)
sys.meta_path.insert(0, NoTraining())
from pathlib import Path
from uuid import UUID
from latch.classifier import build_classifier
from latch.config import Settings
from latch.config.classifier import ClassifierSettings
from latch.contracts import Clause
clf = build_classifier(Settings(classifier=ClassifierSettings(
    mode='onnx', artefact_uri=sys.argv[1], artefact_sha256=sys.argv[2])))
assert len(clf.classify([Clause(clause_id='a', document_id=UUID(int=0), ordinal=0,
                               text='the bond is paid')])) == 1
"""
    subprocess.run(
        [sys.executable, "-c", code, str(path), sha],
        check=True,
        timeout=60,
        env={**os.environ, "HF_HUB_OFFLINE": "1"},
    )


def test_binary_and_multiclass_numeric_heads_match_sklearn():
    sklearn = pytest.importorskip("sklearn.linear_model")
    vectors = np.array([[1, 0], [0, 1], [-1, 0], [0, -1], [1, 1], [-1, -1]])
    from latch.classifier.export import _head  # noqa: PLC0415 — training-only import

    for labels in (["ok", "review"] * 3, ["bond", "fees", "other"] * 2):
        model = sklearn.LogisticRegression().fit(vectors, labels)
        assert np.allclose(probabilities(vectors, _head(model)), model.predict_proba(vectors))


def test_invalid_head_metadata_is_rejected_even_with_matching_pin(bundle, tmp_path):
    path, _, _, _ = bundle
    shutil.copytree(path, tmp_path / "bundle")
    out = tmp_path / "bundle"
    meta = json.loads((out / "metadata.json").read_text())
    meta["category"]["classes"][0] = "not-a-contract-category"
    (out / "metadata.json").write_text(json.dumps(meta), "utf-8")
    with pytest.raises(ValueError, match="classes"):
        OnnxClassifier(out, bundle_sha(out))


def test_manifest_pin_covers_all_runtime_files(bundle):
    path, sha, _, _ = bundle
    manifest = (path / "manifest.json").read_bytes()
    assert hashlib.sha256(manifest).hexdigest() == sha
    assert set(json.loads(manifest)) == {"model.onnx", "metadata.json", "tokenizer.json"}
