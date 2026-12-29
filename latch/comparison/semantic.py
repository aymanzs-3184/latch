"""Pinned MiniLM ONNX embeddings. Only public model weights persist; never input text."""

import hashlib
from collections.abc import Sequence
from pathlib import Path
from threading import Lock

import numpy as np
from numpy.typing import NDArray

REVISION = "751bff37182d3f1213fa05d7196b954e230abad9"
MODEL_ID = "Xenova/all-MiniLM-L6-v2"
DEFAULT_MODEL_DIR = Path(".cache/comparison-minilm")
FILES = {
    "onnx/model_quantized.onnx": "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1",
    # Git blob SHA-1 from the pinned Hugging Face tree (tokenizer is not an LFS object).
    "tokenizer.json": "c17ed520ed8438736732a54957a69306b8822215",
}


class ModelUnavailable(Exception):
    """Run the explicit public-weight preparation step; requests never download a model."""


def verified(path: Path, expected: str) -> bool:
    """Verify an LFS SHA-256 or Git blob identifier before loading a local model asset."""
    if not path.is_file():
        return False
    data = path.read_bytes()
    if len(expected) == 64:  # noqa: PLR2004 — SHA-256 hex length
        return hashlib.sha256(data).hexdigest() == expected
    blob = f"blob {len(data)}\0".encode() + data
    return hashlib.sha1(blob, usedforsecurity=False).hexdigest() == expected


class LocalEmbedder:
    """CPU-only mean-pooled, L2-normalised 384-dimensional sentence embeddings."""

    def __init__(self, model_dir: Path = DEFAULT_MODEL_DIR) -> None:
        self.model_dir = model_dir
        self._lock = Lock()

    def encode(self, texts: Sequence[str]) -> NDArray[np.float32]:
        """Encode in batches of 16; token truncation affects alignment only, never text diffs."""
        with self._lock:
            return self._encode(texts)

    def _encode(self, texts: Sequence[str]) -> NDArray[np.float32]:
        # Lazy imports keep the rest of the API usable without the classifier dependency group.
        try:
            import onnxruntime as ort  # type: ignore[import-untyped]  # noqa: PLC0415
            import tokenizers  # type: ignore[import-untyped]  # noqa: PLC0415
        except ImportError as exc:
            raise ModelUnavailable from exc
        if not hasattr(self, "_session"):
            if not all(verified(self.model_dir / name, sha) for name, sha in FILES.items()):
                raise ModelUnavailable
            options = ort.SessionOptions()
            options.intra_op_num_threads = 2
            self._session = ort.InferenceSession(
                str(self.model_dir / "onnx/model_quantized.onnx"),
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )
            self._tokenizer = tokenizers.Tokenizer.from_file(str(self.model_dir / "tokenizer.json"))
            self._tokenizer.enable_truncation(max_length=256)
            self._tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")  # noqa: S106 — BERT token
        batches: list[NDArray[np.float32]] = []
        for start in range(0, len(texts), 16):
            tokens = self._tokenizer.encode_batch(list(texts[start : start + 16]))
            inputs = {
                "input_ids": np.asarray([t.ids for t in tokens], dtype=np.int64),
                "attention_mask": np.asarray([t.attention_mask for t in tokens], dtype=np.int64),
                "token_type_ids": np.asarray([t.type_ids for t in tokens], dtype=np.int64),
            }
            feed = {node.name: inputs[node.name] for node in self._session.get_inputs()}
            states = np.asarray(self._session.run(None, feed)[0], dtype=np.float32)
            mask = inputs["attention_mask"][..., None].astype(np.float32)
            pooled = (states * mask).sum(axis=1) / np.maximum(mask.sum(axis=1), 1)
            pooled /= np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12)
            batches.append(np.asarray(pooled, dtype=np.float32))
        return np.concatenate(batches) if batches else np.empty((0, 384), dtype=np.float32)
