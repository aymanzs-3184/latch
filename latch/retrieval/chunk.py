"""Section intervals → retrieval chunks (retrieval.md "Chunking").

A section becomes **one chunk** when it is short (≤ `max_tokens`, approximately), and is
otherwise split **on subsection boundaries** — `(1)`, `(2)`, `(4A)` at the start of a line —
with consecutive subsections packed greedily up to the limit. Every chunk's heading carries
the section number and heading (`"s 44 Rent increases"`), so a chunk that is only "(3) The
notice … must include-" still says what it belongs to.

Chunks inherit their interval's validity (`valid_from` inclusive, `valid_to` exclusive or
None), so **chunks are versioned exactly like sections**: a section with three intervals
yields three chunk sets, and a date filter over chunks is a date filter over the law.

Pure functions: no I/O, no model.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from itertools import pairwise
from typing import Final

# A subsection label at the start of a line: (1), (2), (4A), (10).
_SUBSECTION: Final = re.compile(r"^\(\d+[A-Z]{0,2}\)", re.MULTILINE)
# all-MiniLM-L6-v2's WordPiece averages ~1.3 tokens per English word in legislation; the
# limit only decides where to split, so an approximation is enough.
TOKENS_PER_WORD: Final = 1.3
DEFAULT_MAX_TOKENS: Final = 350


@dataclass(frozen=True, slots=True)
class Chunk:
    """One searchable piece of one section, as it stood over one interval."""

    act_id: str
    section_id: str
    text_sha: str  # the SECTION's text_sha (act_sections), not the chunk's
    valid_from: date
    valid_to: date | None  # exclusive; None = still in force
    chunk_ix: int
    heading: str  # "s 44 Rent increases"
    body: str

    @property
    def text(self) -> str:
        """What is embedded and BM25-indexed: heading, then body."""
        return f"{self.heading}\n{self.body}"

    @property
    def content_sha(self) -> str:
        """sha256 of `text`. Identical chunk text across intervals embeds once (index.py)."""
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


def approx_tokens(text: str) -> int:
    """Approximate model tokens in `text` (words x 1.3, rounded up)."""
    words = len(text.split())
    return int(words * TOKENS_PER_WORD + 0.999)


def split_subsections(body: str) -> list[str]:
    """`body` cut before each subsection label at the start of a line.

    Text before the first label (a section's lead-in) stays with the first piece. A body with
    no labels comes back whole.
    """
    starts = [m.start() for m in _SUBSECTION.finditer(body)]
    if not starts:
        return [body.strip()] if body.strip() else []
    if starts[0] != 0:
        starts[0] = 0  # the lead-in joins the first subsection
    bounds = [*starts, len(body)]
    return [body[a:b].strip() for a, b in pairwise(bounds) if body[a:b].strip()]


def section_heading(section_id: str, heading: str) -> str:
    """`"s 44 Rent increases"` — the label every chunk of the section carries."""
    return f"s {section_id} {heading}".strip()


def chunk_section(
    *,
    act_id: str,
    section_id: str,
    heading: str,
    body: str,
    text_sha: str,
    valid_from: date,
    valid_to: date | None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> list[Chunk]:
    """The chunks of one section over one interval, in document order (`chunk_ix` 0, 1, …).

    A single subsection longer than `max_tokens` stays one chunk: cutting inside a
    subsection would separate a condition from the rule it qualifies.
    """
    label = section_heading(section_id, heading)

    def make(ix: int, text: str) -> Chunk:
        return Chunk(act_id, section_id, text_sha, valid_from, valid_to, ix, label, text)

    if approx_tokens(f"{label}\n{body}") <= max_tokens:
        return [make(0, body.strip())]
    budget = max_tokens - approx_tokens(label)
    groups: list[list[str]] = []
    used = 0
    for piece in split_subsections(body):
        cost = approx_tokens(piece)
        if groups and used + cost <= budget:
            groups[-1].append(piece)
            used += cost
        else:
            groups.append([piece])
            used = cost
    return [make(ix, "\n".join(group)) for ix, group in enumerate(groups)]


def chunk_all(
    rows: Iterable[tuple[str, str, str, str, str, date, date | None]],
    *,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> list[Chunk]:
    """Chunk every `(act_id, section_id, heading, body, text_sha, valid_from, valid_to)` row."""
    out: list[Chunk] = []
    for act_id, section_id, heading, body, text_sha, valid_from, valid_to in rows:
        out.extend(
            chunk_section(
                act_id=act_id,
                section_id=section_id,
                heading=heading,
                body=body,
                text_sha=text_sha,
                valid_from=valid_from,
                valid_to=valid_to,
                max_tokens=max_tokens,
            )
        )
    return out


__all__ = [
    "DEFAULT_MAX_TOKENS",
    "Chunk",
    "approx_tokens",
    "chunk_all",
    "chunk_section",
    "section_heading",
    "split_subsections",
]
