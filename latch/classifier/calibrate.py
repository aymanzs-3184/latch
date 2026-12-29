"""Choose an ONNX/embed review threshold on the human-checked development half only."""

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from uuid import UUID

from latch.contracts import Clause
from latch.contracts.ports import ClauseClassifier

from .compare_zero_shot import AI_AUTHORS, split
from .dataset import ClauseRecord, data_sha, load_records
from .metrics import risk_report
from .threshold import choose_threshold


def calibrate(records: Sequence[ClauseRecord], classifier: ClauseClassifier) -> dict[str, object]:
    """Require a fully checked public set; freeze its hash, never classify the test half."""
    if not records or any(
        not r.human_verified or r.author.casefold() in AI_AUTHORS or r.source == "synthetic"
        for r in records
    ):
        raise ValueError("calibration requires a complete human-checked, non-synthetic set")
    if len({r.id for r in records}) != len(records):
        raise ValueError("annotation IDs must be unique")
    trained = getattr(classifier, "training_ids", None)
    if trained is None or set(trained) & {r.id for r in records}:
        raise ValueError("calibration needs known training IDs disjoint from the public set")
    dev = split(records, "dev")
    test = split(records, "test")
    if not test:
        raise ValueError("a held-out test half is required")
    clauses = [
        Clause(clause_id=r.id, document_id=UUID(int=0), ordinal=i, text=r.text)
        for i, r in enumerate(dev)
    ]
    labels = classifier.classify(clauses)
    if [lb.clause_id for lb in labels] != [r.id for r in dev]:
        raise ValueError("classifier labels are incomplete or out of order")
    scores = [lb.risk_score for lb in labels]
    gold = [r.risk for r in dev]
    threshold = choose_threshold(gold, scores, budget=0.02)
    return {
        "status": "development_calibration_only",
        "labels_sha256": data_sha(records),
        "model_ids": sorted({lb.model_id for lb in labels}),
        "review_threshold": threshold,
        "false_flag_budget": 0.02,
        "dev_ids": [r.id for r in dev],
        "held_out_ids": [r.id for r in test],
        "test_scored": False,
        "dev_metrics": risk_report(gold, scores, threshold),
    }


def main() -> None:
    """Write calibration evidence for a pinned ONNX bundle; do not rescore test."""
    from .predict import OnnxClassifier  # noqa: PLC0415 — optional runtime

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    evidence = calibrate(load_records(args.input), OnnxClassifier(args.bundle, args.sha256))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(evidence, indent=2) + "\n", "utf-8")


if __name__ == "__main__":
    main()
