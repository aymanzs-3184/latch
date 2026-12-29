"""Pinned ONNX sentence encoder and numeric LR heads; no training dependencies."""

import hashlib
import importlib
import json
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any, ClassVar

from latch.contracts import Clause, ClauseCategory, ClauseLabel, Risk

from .dataset import normalise

BUNDLE_FILES = ("model.onnx", "tokenizer.json", "metadata.json")
BATCH_SIZE = 16
BINARY_CLASSES = 2
MATRIX_DIMENSIONS = 2


def bundle_sha(bundle: Path) -> str:
    """Write the manifest for a locally exported bundle; return its SHA-256 pin."""
    manifest = {
        name: hashlib.sha256((bundle / name).read_bytes()).hexdigest() for name in BUNDLE_FILES
    }
    payload = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()
    (bundle / "manifest.json").write_bytes(payload)
    return hashlib.sha256(payload).hexdigest()


def _verified_files(bundle: Path, expected_sha: str) -> dict[str, bytes]:
    manifest = (bundle / "manifest.json").read_bytes()
    if not expected_sha or hashlib.sha256(manifest).hexdigest() != expected_sha:
        raise ValueError("ONNX bundle checksum mismatch")
    hashes = json.loads(manifest)
    if not isinstance(hashes, dict) or set(hashes) != set(BUNDLE_FILES):
        raise ValueError("invalid ONNX bundle manifest")
    files = {}
    for name in BUNDLE_FILES:
        payload = (bundle / name).read_bytes()
        if hashlib.sha256(payload).hexdigest() != hashes[name]:
            raise ValueError(f"ONNX bundle checksum mismatch: {name}")
        files[name] = payload
    return files


def probabilities(vectors: Any, head: dict[str, Any]) -> Any:  # noqa: ANN401
    """sklearn logistic-regression probabilities from unit embeddings (float64)."""
    np = importlib.import_module("numpy")
    logits = vectors @ np.asarray(head["coef"], dtype="float64").T + head["intercept"]
    if len(head["classes"]) == BINARY_CLASSES:
        # sklearn binary LR has one coefficient row, not two softmax rows.
        p = np.exp(-np.logaddexp(0, -logits[:, 0]))
        return np.column_stack((1 - p, p))
    logits -= logits.max(axis=1, keepdims=True)
    values = np.exp(logits)
    return values / values.sum(axis=1, keepdims=True)


def _validate_head(head: dict[str, Any], allowed: set[str], *, exact: bool) -> int:
    np = importlib.import_module("numpy")
    classes = head["classes"]
    if (
        len(classes) < BINARY_CLASSES
        or len(classes) != len(set(classes))
        or not set(classes) <= allowed
        or (exact and set(classes) != allowed)
    ):
        raise ValueError("invalid ONNX classifier classes")
    coef = np.asarray(head["coef"], dtype="float64")
    intercept = np.asarray(head["intercept"], dtype="float64")
    rows = 1 if len(classes) == BINARY_CLASSES else len(classes)
    if (
        coef.ndim != MATRIX_DIMENSIONS
        or coef.shape[0] != rows
        or coef.shape[1] < 1
        or intercept.shape != (rows,)
        or not np.isfinite(coef).all()
        or not np.isfinite(intercept).all()
    ):
        raise ValueError("invalid ONNX classifier coefficients")
    return int(coef.shape[1])


class OnnxClassifier:
    """CPU-only embed classifier with all bundle bytes verified before loading."""

    IS_STUB: ClassVar[bool] = False

    def __init__(self, bundle: Path, expected_sha: str, threshold: float | None = None) -> None:
        files = _verified_files(bundle, expected_sha)
        meta = json.loads(files["metadata.json"])
        if meta.get("format") != "latch-embed-onnx-v1":
            raise ValueError("unsupported ONNX bundle format")
        self.threshold = float(meta["threshold"] if threshold is None else threshold)
        if not math.isfinite(self.threshold) or not 0 <= self.threshold <= 1:
            raise ValueError("review threshold must be in [0,1]")
        self.category_head = meta["category"]
        self.risk_head = meta["risk"]
        width = _validate_head(self.category_head, {c.value for c in ClauseCategory}, exact=False)
        if _validate_head(self.risk_head, {r.value for r in Risk}, exact=True) != width:
            raise ValueError("ONNX classifier head dimensions differ")
        self.width = width
        self.training_ids = meta.get("training_ids")
        max_length = meta["max_length"]
        if not isinstance(max_length, int) or isinstance(max_length, bool) or max_length < 1:
            raise ValueError("invalid ONNX tokenizer max_length")
        tokenizers = importlib.import_module("tokenizers")
        self.tok = tokenizers.Tokenizer.from_str(files["tokenizer.json"].decode("utf-8"))
        self.tok.enable_truncation(max_length)
        self.tok.enable_padding(pad_id=meta["pad_token_id"], pad_token=meta["pad_token"])
        ort = importlib.import_module("onnxruntime")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        # Load verified bytes: no unverified external weight files or path re-read.
        self.sess = ort.InferenceSession(
            files["model.onnx"], sess_options=options, providers=["CPUExecutionProvider"]
        )
        inputs = {node.name for node in self.sess.get_inputs()}
        if not {"input_ids", "attention_mask"} <= inputs or inputs - {
            "input_ids",
            "attention_mask",
            "token_type_ids",
        }:
            raise ValueError("unsupported ONNX encoder inputs")
        if "last_hidden_state" not in {node.name for node in self.sess.get_outputs()}:
            raise ValueError("ONNX encoder has no last_hidden_state")
        self.input_names = inputs
        self.model_id = f"onnx-embed@{expected_sha[:12]}"

    def vectors(self, texts: Sequence[str]) -> Any:  # noqa: ANN401 — optional numpy
        """Mean-pooled, unit-normalised encoder vectors, matching EmbedClassifier."""
        np = importlib.import_module("numpy")
        tokens = self.tok.encode_batch([normalise(text) for text in texts])
        feed = {
            "input_ids": np.asarray([t.ids for t in tokens], dtype="int64"),
            "attention_mask": np.asarray([t.attention_mask for t in tokens], dtype="int64"),
        }
        if "token_type_ids" in self.input_names:
            feed["token_type_ids"] = np.asarray([t.type_ids for t in tokens], dtype="int64")
        hidden = self.sess.run(["last_hidden_state"], feed)[0]
        if hidden.shape != (*feed["input_ids"].shape, self.width) or not np.isfinite(hidden).all():
            raise ValueError("invalid ONNX encoder output")
        mask = feed["attention_mask"][..., None].astype(hidden.dtype)
        pooled = (hidden * mask).sum(1) / np.maximum(mask.sum(1), 1)
        return pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12)

    def scores(self, texts: Sequence[str]) -> tuple[Any, Any]:
        """Category probabilities and P(review), used by export parity checks too."""
        vectors = self.vectors(texts)
        return (
            probabilities(vectors, self.category_head),
            probabilities(vectors, self.risk_head)[:, self.risk_head["classes"].index("review")],
        )

    def classify(self, clauses: Sequence[Clause]) -> list[ClauseLabel]:
        """One probability label per clause in input order, batches of at most 16."""
        labels = []
        for start in range(0, len(clauses), BATCH_SIZE):
            batch = clauses[start : start + BATCH_SIZE]
            cats, risks = self.scores([c.text for c in batch])
            for clause, cat, risk in zip(batch, cats, risks, strict=True):
                scores = dict.fromkeys(ClauseCategory, 0.0)
                for name, score in zip(self.category_head["classes"], cat, strict=True):
                    scores[ClauseCategory(name)] = float(score)
                labels.append(
                    ClauseLabel(
                        clause_id=clause.clause_id,
                        category=max(ClauseCategory, key=scores.__getitem__),
                        risk=Risk.REVIEW if risk >= self.threshold else Risk.OK,
                        category_scores=scores,
                        risk_score=float(risk),
                        model_id=self.model_id,
                    )
                )
        return labels
