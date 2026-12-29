"""Score the segmenter against gold clause texts: how many does it cut out exactly?

    python -m latch.extraction.score_segments corpus/manifest.jsonl [--root corpus/out]

The gold file is JSONL, one line per document, `{"document": "<file>", "clauses":
[{"text": ...}, ...]}` (the corpus manifest is already in this shape). Documents are
read with the real text layer, so a .docx needs Gotenberg running (`docker compose up -d
gotenberg`). Pages are not redacted: run it on synthetic leases only.

For every gold clause, the best segment is one of:
- exact:     a segment has the same text (case and whitespace ignored);
- contained: the text is inside a longer segment (it was merged with something);
- missing:   no segment contains it (it was dropped, or cut in two).
`merged` counts segments holding more than one gold clause. Only the totals are printed;
no lease text is.
"""

import argparse
import asyncio
import json
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from latch.config.extraction import ExtractionSettings
from latch.contracts import DocumentRef

from .convert import DOCX
from .render import PDF
from .segment import FormSegmenter
from .text_layer import TextLayer

_CONTENT_TYPES = {".pdf": PDF, ".docx": DOCX}


@dataclass(frozen=True)
class Score:
    """Counts over gold clauses (exact + contained + missing = gold) and segments."""

    gold: int = 0
    exact: int = 0
    contained: int = 0
    missing: int = 0
    segments: int = 0
    merged: int = 0  # segments that hold two or more gold clauses

    def __add__(self, other: "Score") -> "Score":
        return Score(*(a + b for a, b in zip(self.as_tuple(), other.as_tuple(), strict=True)))

    def as_tuple(self) -> tuple[int, ...]:
        return (self.gold, self.exact, self.contained, self.missing, self.segments, self.merged)


def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


def score(gold: Sequence[str], segments: Sequence[str]) -> Score:
    """Compare one document's gold clause texts with its segment texts."""
    segs = [_norm(s) for s in segments]
    golds = [_norm(g) for g in gold]
    exact = sum(1 for g in golds if g in segs)
    contained = sum(1 for g in golds if g not in segs and any(g in s for s in segs))
    merged = sum(1 for s in segs if sum(1 for g in golds if g in s) > 1)
    return Score(
        gold=len(golds),
        exact=exact,
        contained=contained,
        missing=len(golds) - exact - contained,
        segments=len(segs),
        merged=merged,
    )


def _load(gold_file: Path) -> list[tuple[str, list[str]]]:
    """(document, gold texts) per manifest line; lines without clauses are skipped."""
    out: list[tuple[str, list[str]]] = []
    for line in gold_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        texts = [c["text"] for c in row.get("clauses") or [] if c.get("text")]
        if texts:
            out.append((row["document"], texts))
    return out


async def _segments(reader: TextLayer, path: Path) -> list[str]:
    content_type = _CONTENT_TYPES[path.suffix.lower()]
    doc = DocumentRef(
        document_id=uuid4(), case_id=uuid4(), raw_key=str(path), content_type=content_type
    )
    rendered = await reader.read(doc, path.read_bytes())
    return [c.text for c in FormSegmenter().segment(doc, rendered.pages)]


async def run(gold_file: Path, root: Path, settings: ExtractionSettings) -> tuple[Score, int]:
    """Total score over the documents found under `root`, and how many were not found
    (the manifest lists every tier; usually only some are generated)."""
    reader = TextLayer(settings)
    total, skipped = Score(), 0
    for document, gold in _load(gold_file):
        path = root / document
        if not path.is_file():
            skipped += 1
            continue
        total += score(gold, await _segments(reader, path))
    return total, skipped


def summary(s: Score, skipped: int = 0) -> str:
    def pct(n: int) -> str:
        return f"{100 * n / s.gold:.1f}%" if s.gold else "-"

    return (
        f"documents not found (skipped): {skipped}\n"
        f"gold clauses  {s.gold}\n"
        f"  exact       {s.exact} ({pct(s.exact)})\n"
        f"  contained   {s.contained} ({pct(s.contained)})\n"
        f"  missing     {s.missing} ({pct(s.missing)})\n"
        f"segments      {s.segments}, of which {s.merged} hold 2+ gold clauses\n"
    )


def main(argv: Iterable[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("gold", type=Path, help="JSONL with document + clauses[].text per line")
    p.add_argument("--root", type=Path, help="folder the documents are in (default: gold's)")
    p.add_argument("--converter-url", default=ExtractionSettings().docx_converter_url)
    args = p.parse_args(list(argv) if argv is not None else None)
    root = args.root or args.gold.parent
    settings = ExtractionSettings(docx_converter_url=args.converter_url)
    sys.stdout.write(summary(*asyncio.run(run(args.gold, root, settings))))


if __name__ == "__main__":
    main()
