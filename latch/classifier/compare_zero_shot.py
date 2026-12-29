"""Score keyword vs NLI vs hybrid on the human-labelled test clauses.

    python -m latch.classifier.compare_zero_shot latch/classifier/data/public/test-clauses.jsonl
    python -m latch.classifier.compare_zero_shot <file> --out docs/phase-notes/classifier-results.md

Blank slots and rows not yet `human_verified` are skipped. Prints a markdown table:
category accuracy and macro-F1 (with a bootstrap 95% interval), and for `review`: recall,
false-flag rate (P(flagged | gold ok)) and precision, plus seconds per clause.
With so few rows the intervals are wide; the table says how many rows it used.
"""

import argparse
import hashlib
import json
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from uuid import UUID

from latch.contracts import Clause, ClauseCategory, Risk
from latch.contracts.ports import ClauseClassifier

from .dataset import ClauseRecord
from .metrics import bootstrap_ci, category_report, cohen_kappa, risk_report

SMALL_SET = 35  # below this the table carries a warning


LABEL_FIELDS = ("category", "risk", "era", "author")
# Authors whose labels came from an AI (Claude by hand; the llm drafter); never human-verified.
AI_AUTHORS = frozenset({"claude", "llm-draft"})
AI_CAVEAT = (
    "**Caveat:** {n} of these rows were labelled by Claude (AI), not by a person. Claude also "
    "wrote the keyword patterns and the NLI statements, so these numbers probably favour the "
    "classifiers. A person checking the labels (and setting human_verified) removes this caveat."
)


def load_filled(path: Path, *, include_ai_labels: bool = False) -> tuple[list[ClauseRecord], int]:
    """(rows to score, rows with text still waiting for labels or human_verified).

    Rows are scored when a person verified them, or, with `include_ai_labels`, when their
    author is an AI (see AI_CAVEAT).
    """
    records: list[ClauseRecord] = []
    pending = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        raw = json.loads(line)
        if not str(raw.get("text", "")).strip():
            continue  # an unfilled slot
        if any(not str(raw.get(name) or "").strip() for name in LABEL_FIELDS):
            pending += 1  # text collected, a person has not labelled it yet
            continue
        record = ClauseRecord.model_validate(raw)
        ai_labelled = include_ai_labels and record.author in AI_AUTHORS
        if record.human_verified or ai_labelled:
            records.append(record)
        else:
            pending += 1
    return records, pending


def split(records: Sequence[ClauseRecord], part: str) -> list[ClauseRecord]:
    """The `dev` or `test` half (or `all`), fixed and stratified by (category, risk).

    Within each (category, risk) group, rows are ordered by sha256(id) and alternate dev, test,
    dev, ... so both halves get the same mix and the split never depends on the classifiers.
    Tune patterns, statements and thresholds on `dev` only; score `test` once at the end.
    """
    if part == "all":
        return list(records)
    groups: dict[tuple[str, str], list[ClauseRecord]] = {}
    for record in records:
        groups.setdefault((record.category.value, record.risk.value), []).append(record)
    chosen: set[str] = set()
    for group in groups.values():
        ordered = sorted(group, key=lambda r: hashlib.sha256(r.id.encode()).hexdigest())
        for index, record in enumerate(ordered):
            if (index % 2 == 0) == (part == "dev"):
                chosen.add(record.id)
    return [r for r in records if r.id in chosen]


def _macro_f1(gold: Sequence[ClauseCategory], predicted: Sequence[ClauseCategory]) -> float:
    return category_report(gold, predicted)["macro_f1"]


def _percent(value: float | int | None) -> str:
    return "n/a" if value is None else f"{100 * float(value):.0f}%"


def score(
    records: Sequence[ClauseRecord], classifiers: Mapping[str, ClauseClassifier]
) -> list[dict[str, str]]:
    """One table row per classifier, as display strings."""
    clauses = [
        Clause(clause_id=r.id, document_id=UUID(int=0), ordinal=i, text=r.text)
        for i, r in enumerate(records)
    ]
    gold_category = [r.category for r in records]
    gold_risk = [r.risk for r in records]
    rows = []
    for name, classifier in classifiers.items():
        started = time.perf_counter()
        labels = classifier.classify(clauses)
        per_clause = (time.perf_counter() - started) / len(clauses)

        predicted = [label.category for label in labels]
        accuracy = sum(g == p for g, p in zip(gold_category, predicted, strict=True))
        macro = _macro_f1(gold_category, predicted)
        low, high = bootstrap_ci(_macro_f1, gold_category, predicted)

        # The threshold is already applied, so score the flag itself (1 = review).
        flags = [1.0 if label.risk is Risk.REVIEW else 0.0 for label in labels]
        risk = risk_report(gold_risk, flags, 0.5)
        rows.append(
            {
                "classifier": name,
                "category accuracy": f"{accuracy}/{len(records)}",
                "macro-F1 (95% CI)": f"{macro:.2f} ({low:.2f}-{high:.2f})",
                "review recall": _percent(risk["recall"]),
                "false-flag rate": _percent(risk["false_flag_rate"]),
                "review precision": _percent(risk["precision"]),
                "s/clause": f"{per_clause:.3f}",
            }
        )
    return rows


def agreement(records: Sequence[ClauseRecord]) -> str:
    """Cohen's kappa between the two annotators, on rows that have a second label."""
    both = [r for r in records if r.secondary_category is not None]
    if not both:
        return "No second annotations yet, so no human-agreement figure."
    category = cohen_kappa([r.category for r in both], [r.secondary_category for r in both])
    risk = cohen_kappa([r.risk for r in both], [r.secondary_risk for r in both])
    shown = [f"{k:.2f}" if k is not None else "n/a" for k in (category, risk)]
    return f"Human agreement on {len(both)} rows: kappa category {shown[0]}, risk {shown[1]}."


def render(records: Sequence[ClauseRecord], rows: list[dict[str, str]], pending: int) -> str:
    """The markdown report."""
    reviews = sum(r.risk is Risk.REVIEW for r in records)
    out = [
        f"Test clauses: {len(records)} scored ({reviews} review, "
        f"{len(records) - reviews} ok); {pending} filled but not yet labelled or verified.",
    ]
    ai_rows = sum(r.author in AI_AUTHORS and not r.human_verified for r in records)
    if ai_rows:
        out.append(AI_CAVEAT.format(n=ai_rows))
    if len(records) < SMALL_SET:
        out.append(f"**Warning:** fewer than {SMALL_SET} rows; treat these numbers as rough.")
    out.append("")
    headers = list(rows[0])
    out.append("| " + " | ".join(headers) + " |")
    out.append("|" + "---|" * len(headers))
    for row in rows:
        out.append("| " + " | ".join(row[h] for h in headers) + " |")
    out += ["", agreement(records)]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m latch.classifier.compare_zero_shot")
    parser.add_argument("clauses", type=Path)
    parser.add_argument("--out", type=Path, help="also write the table to this markdown file")
    parser.add_argument(
        "--include-ai-labels",
        action="store_true",
        help="also score rows Claude labelled; the report then carries a caveat",
    )
    parser.add_argument(
        "--split",
        choices=("dev", "test", "all"),
        default="test",
        help="dev = tune on this half; test = the half reported (default); all = both",
    )
    parser.add_argument(
        "--with-embed",
        type=Path,
        metavar="TRAIN_JSONL",
        help="also train and score embeddings+LR on this file plus the dev half (never test)",
    )
    parser.add_argument(
        "--with-finetune",
        type=Path,
        nargs="+",
        metavar="BUNDLE_DIR",
        help="also score fine-tuned bundles from train_finetune (one row per seed)",
    )
    parser.add_argument(
        "--with-llm",
        action="store_true",
        help="also score the llm classifier (calls OpenAI unless cassettes exist; costs money)",
    )
    args = parser.parse_args(argv)

    loaded, pending = load_filled(args.clauses, include_ai_labels=args.include_ai_labels)
    records = split(loaded, args.split)
    if not records:
        sys.stdout.write(f"No verified clauses yet ({pending} filled, not verified).\n")
        return 1

    # Imported here so the module loads without the NLI model installed.
    from .keywords import KeywordClassifier  # noqa: PLC0415
    from .nli import CrossEncoderScorer, HybridClassifier, NliClassifier  # noqa: PLC0415

    nli = NliClassifier(CrossEncoderScorer())
    classifiers: dict[str, ClauseClassifier] = {
        "keywords": KeywordClassifier(),
        "nli": nli,
        "hybrid": HybridClassifier(nli),
    }
    if args.with_embed:
        from . import embed  # noqa: PLC0415

        extra, _ = load_filled(args.with_embed, include_ai_labels=args.include_ai_labels)
        training = [*extra, *split(loaded, "dev")]
        if any(r.id in {t.id for t in training} for r in records):
            raise SystemExit("the scored rows overlap the training rows; use --split test")
        encoder = embed.Encoder()
        classifiers["embed"] = embed.EmbedClassifier(embed.fit(training, encoder), encoder)
    for bundle in args.with_finetune or []:
        import json as _json  # noqa: PLC0415

        from .finetune import FinetunedClassifier  # noqa: PLC0415

        meta = _json.loads((bundle / "metadata.json").read_text(encoding="utf-8"))
        classifiers[f"finetune s{meta['seed']}"] = FinetunedClassifier(bundle, meta["model_sha256"])
    llm = None
    if args.with_llm:
        from latch.config import Settings  # noqa: PLC0415

        from . import build_llm  # noqa: PLC0415

        llm = build_llm(Settings())
        classifiers["llm"] = llm
    report = f"Split: {args.split}\n" + render(records, score(records, classifiers), pending)
    sys.stdout.write(report)
    if llm is not None:
        # Token use of this run (0 when every answer came from a cassette).
        sys.stdout.write(f"llm usage this run: {llm.usage}\n")
    if args.out:
        args.out.write_text(report, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
