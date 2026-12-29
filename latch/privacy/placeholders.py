"""Stable per-document placeholder numbering: [PERSON_1], [PERSON_2], [EMAIL_1] …

One `Placeholders` lives for one `redact()` call and is then dropped. The original ->
placeholder map is **never persisted or logged**: it is the re-identification key.
"""

from __future__ import annotations

import re
from typing import Final

from latch.privacy.patterns import EDGE_PUNCT, Kind

_SPACE: Final = re.compile(r"\s+")


def norm(kind: Kind, original: str) -> str:
    """The identity key of a detected value: the same person spelled the same way (ignoring
    case, spacing and edge punctuation) gets the same placeholder."""
    text = _SPACE.sub(" ", original).strip().strip(EDGE_PUNCT).casefold()
    if kind == "PHONE":
        digits = "".join(c for c in text if c.isdigit())
        # +61 4xx… and 04xx… are the same number.
        return "0" + digits[2:] if digits.startswith("61") else digits
    if kind in ("PASSPORT", "VISA"):
        return text.replace(" ", "")
    return text


class Placeholders:
    """Hands out `[KIND_n]`, numbering each kind from 1 in order of first appearance."""

    def __init__(self) -> None:
        self._seen: dict[tuple[Kind, str], str] = {}
        self._count: dict[Kind, int] = {}

    def get(self, kind: Kind, original: str) -> str:
        """The placeholder for `original`, allocating the next number on first sight."""
        key = (kind, norm(kind, original))
        found = self._seen.get(key)
        if found is None:
            n = self._count.get(kind, 0) + 1
            self._count[kind] = n
            found = self._seen[key] = f"[{kind}_{n}]"
        return found


__all__ = ["Placeholders", "norm"]
