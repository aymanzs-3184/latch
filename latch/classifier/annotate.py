"""Blind human annotation helper. Text is shown only in the interactive terminal."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from latch.contracts import ClauseCategory, Risk

from .dataset import ClauseRecord


def record_answer(
    row: dict[str, Any], author: str, category: str, risk: str, *, secondary: bool = False
) -> dict[str, Any]:
    """Validate a person's explicit answers, preserving text, notes and provenance."""
    if not author.strip() or author.strip().casefold() in {"claude", "llm-draft", "ai"}:
        raise ValueError("a human annotator's initials are required")
    changed = dict(row)
    if secondary:
        if not row.get("human_verified") or author.strip() == row.get("author"):
            raise ValueError("second annotation requires a different person after first review")
        changed.update(
            secondary_author=author.strip(), secondary_category=category, secondary_risk=risk
        )
    else:
        changed.update(author=author.strip(), category=category, risk=risk, human_verified=True)
    return ClauseRecord.model_validate(changed).model_dump(mode="json")


def _write(path: Path, rows: list[dict[str, Any]]) -> None:
    """Checkpoint complete answers after every row, without modifying the source file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), "utf-8"
    )
    temporary.replace(path)


def main() -> None:  # noqa: PLR0912, PLR0915 — sequential human dialogue and checkpointing
    """Collect category and risk independently of any existing AI/model answers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--author", required=True)
    parser.add_argument("--secondary", action="store_true")
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()
    if args.input.resolve() == args.out.resolve():
        parser.error("use a separate output file so the source is preserved")
    if args.limit < 1:
        parser.error("limit must be positive")
    source = [
        json.loads(line) for line in args.input.read_text("utf-8").splitlines() if line.strip()
    ]
    rows = source
    if args.out.exists():
        rows = [
            json.loads(line) for line in args.out.read_text("utf-8").splitlines() if line.strip()
        ]
        if [(r["id"], r["text"]) for r in rows] != [(r["id"], r["text"]) for r in source]:
            parser.error("resume file IDs/text differ from the source")
    if len({r["id"] for r in rows}) != len(rows):
        parser.error("input IDs must be unique")
    sys.stdout.write(
        "Risk means worth asking about, not legality. AI labels are hidden.\n"
        "Categories: " + ", ".join(c.value for c in ClauseCategory) + "\n"
        "Enter q to stop, s to skip. Blank annotation slots need human text first.\n"
    )
    completed = 0
    for index, row in enumerate(rows):
        if not row.get("text", "").strip():
            continue
        if args.secondary:
            if row.get("secondary_author") or not row.get("human_verified"):
                continue
        elif row.get("human_verified"):
            continue
        sys.stdout.write(f"\n[{row['id']}] {row['text']}\n")
        category = input("Category: ").strip()
        if category == "q":
            break
        if category == "s":
            continue
        risk = input("Risk (ok/review, q to stop): ").strip()
        if risk == "q":
            break
        if category not in {c.value for c in ClauseCategory} or risk not in {r.value for r in Risk}:
            sys.stdout.write("Invalid category/risk; skipped without recording.\n")
            continue
        if input("Record these as your own human answers? (yes): ").strip() != "yes":
            continue
        try:
            rows[index] = record_answer(row, args.author, category, risk, secondary=args.secondary)
        except ValueError:
            sys.stdout.write("Invalid annotation or author; nothing recorded for this row.\n")
            continue
        _write(args.out, rows)
        completed += 1
        if completed >= args.limit:
            break
    sys.stdout.write(f"\nRecorded {completed} human answers this session.\n")


if __name__ == "__main__":
    main()
