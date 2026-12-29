"""Draft labels for unlabelled clauses with the llm classifier; people then check them.

    python -m latch.classifier.draft_labels latch/classifier/data/public/train-clauses.jsonl

Only rows with no category/risk yet are drafted. They get `author: "llm-draft"` and
`human_verified: false`; a person who checks a row sets their initials and `true`.
Calls OpenAI unless the answers are already cassetted (costs money; see classifier-results.md).
"""

import argparse
import json
import re
import sys
from pathlib import Path
from uuid import UUID

from latch.config import Settings
from latch.contracts import Clause

from . import build_llm

DRAFT_AUTHOR = "llm-draft"
BATCH = 40
LEGACY_WORDS = re.compile(r"\b(tenant|landlord|lessor)s?\b", re.IGNORECASE)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m latch.classifier.draft_labels")
    parser.add_argument("clauses", type=Path)
    args = parser.parse_args(argv)

    rows = [json.loads(line) for line in args.clauses.read_text(encoding="utf-8").splitlines()]
    todo = [r for r in rows if r["text"].strip() and not (r["category"] and r["risk"])]
    llm = build_llm(Settings())

    # Fixed batches, so the cassettes match on every re-run.
    drafted = 0
    for start in range(0, len(todo), BATCH):
        batch = todo[start : start + BATCH]
        clauses = [
            Clause(clause_id=r["id"], document_id=UUID(int=0), ordinal=i, text=r["text"])
            for i, r in enumerate(batch)
        ]
        for row, label in zip(batch, llm.classify(clauses), strict=True):
            if not label.model_id.startswith("llm-"):
                continue  # the model failed and keywords answered: leave the row for a person
            row["category"] = label.category.value
            row["risk"] = label.risk.value
            row["era"] = "pre_2021" if LEGACY_WORDS.search(row["text"]) else "from_2021_03_29"
            row["author"] = DRAFT_AUTHOR
            row["human_verified"] = False
            drafted += 1

    args.clauses.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    sys.stdout.write(f"drafted {drafted} of {len(todo)} rows; llm usage {llm.usage}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
