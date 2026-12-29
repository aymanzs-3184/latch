"""Fine-tune the clause encoder for several seeds and save one bundle per seed.

    python -m latch.classifier.train_finetune --out runs/finetune --include-ai-labels

Training rows: data/public/train-clauses.jsonl. Validation rows: the DEV half of
test-clauses.jsonl (epoch + threshold). The test half is never read here.
Score the bundles on the test half with:
    python -m latch.classifier.compare_zero_shot <test file> --include-ai-labels \
        --split test --with-finetune runs/finetune/seed-13 runs/finetune/seed-42 ...
"""

import argparse
import sys
import time
from pathlib import Path

from .compare_zero_shot import load_filled, split
from .dataset import data_sha

DATA = Path(__file__).resolve().parent / "data" / "public"
SEEDS = (13, 42, 1337)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m latch.classifier.train_finetune")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seeds", type=int, nargs="+", default=list(SEEDS))
    parser.add_argument("--include-ai-labels", action="store_true")
    args = parser.parse_args(argv)

    # Imported here so --help works without torch.
    from . import finetune  # noqa: PLC0415

    training, _ = load_filled(
        DATA / "train-clauses.jsonl", include_ai_labels=args.include_ai_labels
    )
    tests, _ = load_filled(DATA / "test-clauses.jsonl", include_ai_labels=args.include_ai_labels)
    validation = split(tests, "dev")
    if not training or not validation:
        sys.stdout.write("Need labelled training and validation rows (try --include-ai-labels).\n")
        return 1
    sha = data_sha([*training, *validation])
    sys.stdout.write(f"training {len(training)} rows, validation {len(validation)} rows\n")

    for seed in args.seeds:
        started = time.monotonic()
        result = finetune.train(training, validation, seed)
        model_sha = finetune.save(result, args.out / f"seed-{seed}", seed, sha)
        sys.stdout.write(
            f"seed {seed}: best epoch {result.best_epoch}, val macro-F1 "
            f"{result.val_macro_f1:.2f}, val review recall {result.val_review_recall}, "
            f"val false flags {result.val_false_flag_rate}, threshold {result.threshold:.3f}, "
            f"{time.monotonic() - started:.0f}s, sha {model_sha[:12]}\n"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
