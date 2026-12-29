"""Export the frozen mean-pooled embed model through Optimum; training environment only."""

import argparse
import importlib
import json
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import embed
from .dataset import normalise
from .predict import OnnxClassifier, bundle_sha

PARITY_TOLERANCE = 1e-3
ENCODER_MODULES = 3


def _head(model: Any) -> dict[str, Any]:  # noqa: ANN401 — sklearn training object
    return {
        "classes": [str(c) for c in model.classes_],
        "coef": model.coef_.tolist(),
        "intercept": model.intercept_.tolist(),
    }


def _export_embed(
    model: embed.EmbedModel, encoder: embed.Encoder, out: Path, validation_texts: Sequence[str]
) -> str:
    """Export local mean-pool + normalise encoder; enforce probability parity <1e-3.

    Validation texts must be development/validation rows, never the held-out test half.
    Returns the manifest SHA-256 used by ClassifierSettings. No labels are inferred here.
    """
    if not validation_texts:
        raise ValueError("export requires validation texts for parity")
    if out.exists():
        raise ValueError("export output already exists; choose a new bundle directory")
    if encoder.name != model.encoder_name:
        raise ValueError("encoder does not match the trained embed model")
    st = encoder._model
    modules = list(st.children())
    # Other pooling, prompts or Dense layers would silently change embeddings.
    if (
        len(modules) != ENCODER_MODULES
        or type(modules[0]).__name__ != "Transformer"
        or type(modules[1]).__name__ != "Pooling"
        or type(modules[2]).__name__ != "Normalize"
        or any(st.prompts.values())
        or st.truncate_dim is not None
    ):
        raise ValueError("export supports Transformer + mean Pooling + Normalize only")
    pooling = modules[1].get_config_dict()
    enabled = {k for k, v in pooling.items() if k.startswith("pooling_mode_") and v}
    if enabled != {"pooling_mode_mean_tokens"} and pooling.get("pooling_mode") not in (
        "mean",
        ["mean"],
        ("mean",),
    ):
        raise ValueError("export requires mean-token pooling only")
    tokenizer = modules[0].tokenizer
    if not tokenizer.is_fast or tokenizer.pad_token_id is None:
        raise ValueError("export requires a fast tokenizer with a padding token")
    out.mkdir(parents=True)
    optimum = importlib.import_module("optimum.exporters.onnx")
    with tempfile.TemporaryDirectory() as scratch:
        modules[0].auto_model.save_pretrained(scratch)
        tokenizer.save_pretrained(scratch)
        optimum.main_export(
            scratch,
            output=out,
            task="feature-extraction",
            opset=17,
            device="cpu",
            local_files_only=True,
        )
    tokenizer.backend_tokenizer.save(str(out / "tokenizer.json"))
    metadata = {
        "format": "latch-embed-onnx-v1",
        "backbone": model.encoder_name,
        "threshold": model.threshold,
        "trained_on": model.trained_on,
        "training_ids": model.training_ids,
        "max_length": st.max_seq_length,
        "pad_token_id": tokenizer.pad_token_id,
        "pad_token": tokenizer.pad_token,
        "category": _head(model.category),
        "risk": _head(model.risk),
    }
    (out / "metadata.json").write_text(json.dumps(metadata, indent=2) + "\n", "utf-8")
    sha = bundle_sha(out)
    exported = OnnxClassifier(out, sha)
    np = importlib.import_module("numpy")
    max_error = 0.0
    max_logit_error = 0.0
    for start in range(0, len(validation_texts), 16):
        texts = [normalise(t) for t in validation_texts[start : start + 16]]
        vectors = encoder.encode(texts)
        categories = model.category.predict_proba(vectors)
        review = model.risk.predict_proba(vectors)[:, list(model.risk.classes_).index("review")]
        actual_cat, actual_risk = exported.scores(texts)
        onnx_vectors = exported.vectors(texts)
        logit_error = max(
            float(
                np.max(
                    np.abs(head.decision_function(vectors) - head.decision_function(onnx_vectors))
                )
            )
            for head in (model.category, model.risk)
        )
        max_logit_error = max(max_logit_error, logit_error)
        error = max(
            float(np.max(np.abs(actual_cat - categories))),
            float(np.max(np.abs(actual_risk - review))),
        )
        max_error = max(max_error, error)
        if (
            not np.isfinite(error)
            or error >= PARITY_TOLERANCE
            or not np.isfinite(logit_error)
            or logit_error >= PARITY_TOLERANCE
            or not np.array_equal(actual_cat.argmax(1), categories.argmax(1))
            or not np.array_equal(actual_risk >= model.threshold, review >= model.threshold)
        ):
            raise ValueError("ONNX parity failed; bundle must not be deployed")
    # Part of the pinned metadata, so the deployment pin proves parity was recorded.
    metadata["parity"] = {
        "validation_count": len(validation_texts),
        "max_probability_error": max_error,
        "max_logit_error": max_logit_error,
    }
    (out / "metadata.json").write_text(json.dumps(metadata, indent=2) + "\n", "utf-8")
    return bundle_sha(out)


def export_embed(
    model: embed.EmbedModel, encoder: embed.Encoder, out: Path, validation_texts: Sequence[str]
) -> str:
    """Publish a bundle atomically only after validation parity succeeds (<1e-3 logits)."""
    if out.exists():
        raise ValueError("export output already exists; choose a new bundle directory")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as scratch:
        staged = Path(scratch) / "bundle"
        sha = _export_embed(model, encoder, staged, validation_texts)
        staged.replace(out)
    return sha


def main() -> None:
    """Export a trusted local joblib after verifying its training-time SHA-256."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artefact", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument(
        "--validation",
        type=Path,
        required=True,
        help="JSONL validation split containing text; never test rows",
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    model = embed.load(args.artefact, args.sha256)
    texts = [
        json.loads(line)["text"]
        for line in args.validation.read_text("utf-8").splitlines()
        if line.strip()
    ]
    sha = export_embed(model, embed.Encoder(model.encoder_name), args.out, texts)
    # Pin is output as an artefact, never via clause-bearing logs.
    (args.out / "bundle.sha256").write_text(sha + "\n", "utf-8")


if __name__ == "__main__":
    main()
