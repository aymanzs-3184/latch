"""Reproducible local P6 benchmark: prepare/calibrate first, score frozen test once."""

import argparse
import hashlib
import importlib.metadata
import json
import math
import sys
import time
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from uuid import UUID

from latch.contracts import Clause, ClauseCategory, ClauseLabel, Risk
from latch.contracts.ports import ClauseClassifier

from .calibrate import calibrate
from .compare_zero_shot import AI_AUTHORS, split
from .dataset import ClauseRecord, data_sha, load_records, near_duplicate, write_records
from .keywords import KeywordClassifier
from .metrics import bootstrap_ci, category_report, paired_bootstrap_delta, risk_report
from .predict import OnnxClassifier, bundle_sha

CONFIDENCE_Z = 1.959963984540054


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", "utf-8")


def audit_training(
    training: Sequence[ClauseRecord], public: Sequence[ClauseRecord]
) -> tuple[list[ClauseRecord], dict[str, Any]]:
    """Keep training disjoint from all public rows, including near duplicates (Jaccard .8)."""
    if not training or not public:
        raise ValueError("nonempty training and public sets required")
    if len({r.id for r in [*training, *public]}) != len(training) + len(public):
        raise ValueError("training/public IDs must be unique and disjoint")
    if any(
        not r.human_verified or r.author.casefold() in AI_AUTHORS or r.source == "synthetic"
        for r in public
    ):
        raise ValueError("public labels must be confirmed and non-synthetic")
    development, held_out = split(public, "dev"), split(public, "test")
    if any(near_duplicate(a.text, b.text) for a in development for b in held_out):
        raise ValueError("development/test near-duplicate overlap requires a new split review")
    kept: list[ClauseRecord] = []
    excluded = []
    for row in sorted(training, key=lambda r: r.id):
        if any(near_duplicate(row.text, other.text) for other in [*public, *kept]):
            excluded.append(row.id)
        else:
            kept.append(row)
    return kept, {
        "training_input_count": len(training),
        "training_retained": len(kept),
        "training_excluded_ids": excluded,
        "training_unverified": sum(not r.human_verified for r in kept),
        "training_category_counts": dict(Counter(r.category.value for r in kept)),
        "training_risk_counts": dict(Counter(r.risk.value for r in kept)),
        "public_count": len(public),
        "development_count": len(development),
        "held_out_count": len(held_out),
        "near_duplicate_threshold": 0.8,
        "public_data_sha256": data_sha(public),
        "training_data_sha256": data_sha(kept),
    }


def _clauses(rows: Sequence[ClauseRecord]) -> list[Clause]:
    return [
        Clause(clause_id=r.id, document_id=UUID(int=0), ordinal=i, text=r.text)
        for i, r in enumerate(rows)
    ]


def prepare_run(args: argparse.Namespace) -> None:
    """Train without public rows, export, calibrate ONNX on dev, then freeze test inputs."""
    from . import embed  # noqa: PLC0415 — training environment only
    from .export import export_embed  # noqa: PLC0415

    if args.out.exists():
        raise ValueError("run directory exists; refusing to overwrite a previous experiment")
    public = load_records(args.public)
    training, audit = audit_training(load_records(args.training), public)
    if audit["training_unverified"] and not args.allow_draft_training:
        raise ValueError("unverified training labels require --allow-draft-training")
    source = json.loads(args.model_source.read_text("utf-8"))
    if Path(source["snapshot_path"]).resolve() != args.encoder.resolve():
        raise ValueError("encoder path does not match the recorded model snapshot")
    args.out.mkdir(parents=True)
    development = split(public, "dev")
    write_records(args.out / "training.jsonl", training)
    write_records(args.out / "public.jsonl", public)
    _write_json(args.out / "data-audit.json", audit)
    sys.stdout.write("Data audited; training the fixed embed model without public rows.\n")
    encoder = embed.Encoder(str(args.encoder.resolve()))
    model = embed.fit(training, encoder)
    joblib_sha = embed.save(model, args.out / "model.joblib")
    initial_threshold = model.threshold
    initial_pin = export_embed(model, encoder, args.out / "onnx", [r.text for r in development])
    candidate = OnnxClassifier(args.out / "onnx", initial_pin)
    evidence = calibrate(public, candidate)
    # Calibrate the actual production numerical path rather than thresholding near-equal
    # PyTorch probabilities: a one-ULP boundary can flip a flag after conversion.
    metadata_path = args.out / "onnx/metadata.json"
    meta = json.loads(metadata_path.read_text("utf-8"))
    meta["parity"]["threshold_used"] = initial_threshold
    meta["threshold"] = evidence["review_threshold"]
    meta["calibration"] = evidence
    _write_json(metadata_path, meta)
    final_pin = bundle_sha(args.out / "onnx")
    (args.out / "onnx/bundle.sha256").write_text(final_pin + "\n", "utf-8")
    frozen = OnnxClassifier(args.out / "onnx", final_pin)
    checked = calibrate(public, frozen)
    if checked["review_threshold"] != evidence["review_threshold"]:
        raise ValueError("threshold is not reproducible after bundle publication")
    _write_json(args.out / "calibration.json", evidence)
    packages = (
        "numpy",
        "scikit-learn",
        "sentence-transformers",
        "torch",
        "transformers",
        "optimum",
        "optimum-onnx",
        "onnx",
        "onnxruntime",
        "tokenizers",
    )
    frozen_state = {
        "format": "latch-local-benchmark-v1",
        "status": "calibrated_test_unseen",
        "audit": audit,
        "model_source": {k: v for k, v in source.items() if k != "snapshot_path"},
        "seed": embed.SEED,
        "training_threshold_method": "5-fold OOF, 2% false-flag budget",
        "training_oof_threshold": initial_threshold,
        "deployment_threshold_method": "ONNX public development scores, 2% false-flag budget",
        "deployment_threshold": evidence["review_threshold"],
        "development_ids": [r.id for r in development],
        "held_out_ids": [r.id for r in split(public, "test")],
        "public_file_sha256": _sha(args.out / "public.jsonl"),
        "training_file_sha256": _sha(args.out / "training.jsonl"),
        "joblib_sha256": joblib_sha,
        "bundle_sha256": final_pin,
        "keyword_model_id": KeywordClassifier().model_id,
        "versions": {p: importlib.metadata.version(p) for p in packages},
        "calibration": evidence,
        "export_parity": meta["parity"],
        "reference_label_status": "Fubin-approved; independent blind labels not established",
        "live_llm_evaluated": False,
    }
    _write_json(args.out / "frozen.json", frozen_state)
    sys.stdout.write("ONNX exported and development threshold frozen. Test has not been scored.\n")


def wilson(successes: int, total: int) -> list[float] | None:
    """Two-sided 95% Wilson interval for a binomial count; None without observations."""
    if total < 0 or not 0 <= successes <= total:
        raise ValueError("invalid binomial counts")
    if not total:
        return None
    z2 = CONFIDENCE_Z**2
    p = successes / total
    denominator = 1 + z2 / total
    centre = (p + z2 / (2 * total)) / denominator
    radius = CONFIDENCE_Z * math.sqrt(p * (1 - p) / total + z2 / (4 * total**2)) / denominator
    return [max(0.0, centre - radius), min(1.0, centre + radius)]


def summarise(
    rows: Sequence[ClauseRecord], labels: Sequence[ClauseLabel], threshold: float
) -> dict[str, Any]:
    """Category, risk and uncertainty metrics, preserving per-ID predictions without text."""
    if [r.id for r in rows] != [lb.clause_id for lb in labels]:
        raise ValueError("classifier output must match input IDs and order")
    gold_cat, predicted = [r.category for r in rows], [lb.category for lb in labels]
    gold_risk, scores = [r.risk for r in rows], [lb.risk_score for lb in labels]
    category = category_report(gold_cat, predicted)
    correct = sum(a == b for a, b in zip(gold_cat, predicted, strict=True))
    tp = sum(
        r.risk is Risk.REVIEW and lb.risk is Risk.REVIEW for r, lb in zip(rows, labels, strict=True)
    )
    fp = sum(
        r.risk is Risk.OK and lb.risk is Risk.REVIEW for r, lb in zip(rows, labels, strict=True)
    )
    positive = sum(r.risk is Risk.REVIEW for r in rows)
    negative = len(rows) - positive
    return {
        "rows": len(rows),
        "model_ids": sorted({lb.model_id for lb in labels}),
        "threshold": threshold,
        "category_correct": correct,
        "category_accuracy": correct / len(rows),
        "category": category,
        "macro_f1_ci95": bootstrap_ci(
            lambda y, p: category_report(y, p)["macro_f1"], gold_cat, predicted
        ),
        "risk": risk_report(gold_risk, scores, threshold),
        "risk_counts": {"tp": tp, "fp": fp, "fn": positive - tp, "tn": negative - fp},
        "review_recall_ci95": wilson(tp, positive),
        "false_flag_rate_ci95": wilson(fp, negative),
        "predictions": [lb.model_dump(mode="json") for lb in labels],
    }


def verify_frozen(run: Path) -> dict[str, Any]:
    """Reject data, model or baseline drift before any held-out inference."""
    state: dict[str, Any] = json.loads((run / "frozen.json").read_text("utf-8"))
    expected = {
        "public.jsonl": state["public_file_sha256"],
        "training.jsonl": state["training_file_sha256"],
        "model.joblib": state["joblib_sha256"],
        "onnx/manifest.json": state["bundle_sha256"],
    }
    if any(_sha(run / path) != sha for path, sha in expected.items()):
        raise ValueError("frozen data/model checksum mismatch")
    if KeywordClassifier().model_id != state["keyword_model_id"]:
        raise ValueError("keyword baseline changed since calibration")
    if (run / "test-started.json").exists():
        raise ValueError("test scoring already started; refusing automatic repeated test use")
    return state


def score_test(run: Path) -> None:
    """Score frozen held-out rows once; no retraining or threshold changes in this stage."""
    state = verify_frozen(run)
    rows = split(load_records(run / "public.jsonl"), "test")
    if [r.id for r in rows] != state["held_out_ids"]:
        raise ValueError("held-out split differs from the frozen IDs")
    classifiers: dict[str, ClauseClassifier] = {
        "onnx_embed": OnnxClassifier(run / "onnx", state["bundle_sha256"]),
        "keywords": KeywordClassifier(),
    }
    with (run / "test-started.json").open("x", encoding="utf-8") as stream:
        json.dump(
            {"frozen_sha256": _sha(run / "frozen.json"), "test_ids": state["held_out_ids"]}, stream
        )
    results: dict[str, Any] = {}
    predictions: dict[str, list[ClauseCategory]] = {}
    for name, classifier in classifiers.items():
        started = time.perf_counter()
        labels = classifier.classify(_clauses(rows))
        elapsed = time.perf_counter() - started
        threshold = float(state["deployment_threshold"]) if name == "onnx_embed" else 0.5
        results[name] = summarise(rows, labels, threshold)
        results[name]["seconds_total"] = elapsed
        results[name]["seconds_per_clause"] = elapsed / len(rows)
        predictions[name] = [lb.category for lb in labels]
    delta = paired_bootstrap_delta(
        lambda y, p: category_report(y, p)["macro_f1"],
        [r.category for r in rows],
        predictions["keywords"],
        predictions["onnx_embed"],
    )
    evidence = {
        "status": "local_held_out_benchmark_complete",
        "frozen": state,
        "frozen_sha256": _sha(run / "frozen.json"),
        "test": results,
        "paired_bootstrap_macro_f1_delta": delta,
        "live_llm_evaluated": False,
    }
    _write_json(run / "results.json", evidence)
    sys.stdout.write(
        "Frozen held-out ONNX and keyword evaluation completed; results.json written.\n"
    )


def main() -> None:
    """Run training/calibration separately from the one-time test evaluation."""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="stage", required=True)
    prepare = sub.add_parser("prepare")
    prepare.add_argument("--training", type=Path, required=True)
    prepare.add_argument("--public", type=Path, required=True)
    prepare.add_argument("--encoder", type=Path, required=True)
    prepare.add_argument("--model-source", type=Path, required=True)
    prepare.add_argument("--allow-draft-training", action="store_true")
    prepare.add_argument("--out", type=Path, required=True)
    final = sub.add_parser("score-test")
    final.add_argument("--run", type=Path, required=True)
    args = parser.parse_args()
    if args.stage == "prepare":
        prepare_run(args)
    else:
        score_test(args.run)


if __name__ == "__main__":
    main()
