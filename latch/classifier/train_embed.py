"""Train the embeddings + logistic-regression classifier and save a pinned artefact.

    python -m latch.classifier.train_embed --out runs/embed-v1/model.joblib --include-ai-labels

Trains on data/public/train-clauses.jsonl plus the DEV half of test-clauses.jsonl, never the
test half. Prints the artefact's sha256: set LATCH_CLASSIFIER__MODE=embed,
LATCH_CLASSIFIER__ARTEFACT_URI=<out> and LATCH_CLASSIFIER__ARTEFACT_SHA256=<sha>.
"""

import argparse
import sys
from pathlib import Path

from . import embed
from .compare_zero_shot import load_filled, split
from .dataset import ClauseRecord

DATA = Path(__file__).resolve().parent / "data" / "public"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m latch.classifier.train_embed")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--include-ai-labels", action="store_true")
    parser.add_argument("--input", type=Path, default=DATA / "train-clauses.jsonl")
    parser.add_argument(
        "--no-public-dev",
        action="store_true",
        help="keep the entire public set unseen for later human calibration",
    )
    args = parser.parse_args(argv)

    extra, _ = load_filled(args.input, include_ai_labels=args.include_ai_labels)
    tests: list[ClauseRecord] = []
    if not args.no_public_dev:
        tests, _ = load_filled(
            DATA / "test-clauses.jsonl", include_ai_labels=args.include_ai_labels
        )
    training = [*extra, *split(tests, "dev")]
    if not training:
        sys.stdout.write("No labelled training rows (try --include-ai-labels).\n")
        return 1

    model = embed.fit(training, embed.Encoder())
    sha = embed.save(model, args.out)
    sys.stdout.write(
        f"trained on {len(training)} rows; review threshold {model.threshold:.4f}\n"
        f"artefact {args.out}\nsha256 {sha}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
