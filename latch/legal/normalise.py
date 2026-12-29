"""L3 - text normalisation used for hashing section text.

`text_sha = sha256(normalise(heading) + "\\n" + normalise(body))`.

The point is narrow and important: **a formatting-only change must not create a new
interval**. The published versions are re-typeset constantly - a curly quote becomes
straight, an en dash becomes a hyphen, a run is split in two - and none of that changes
the law. If the hash moved every time, `section_intervals` would fill with spurious rows
and `changed --version N` would report hundreds of sections that did not change.

So normalisation is deliberately lossy in the ways that do not matter and lossless in the
ways that do: digits, letters, and the order of words are never touched.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Final

# Codepoints are written as integers, not as literal characters: this module's whole job
# is handling characters that look identical to one another, so the source must be
# unambiguous about which one it means. str.translate takes an ordinal-keyed map directly.
_QUOTES: Final[dict[int, str]] = {
    0x2018: "'",
    0x2019: "'",
    0x201A: "'",
    0x201B: "'",  # single quotes
    0x201C: '"',
    0x201D: '"',
    0x201E: '"',
    0x201F: '"',  # double quotes
    0x2032: "'",
    0x2033: '"',  # prime, double prime
    0x00AB: '"',
    0x00BB: '"',  # guillemets
}
# Dashes and hyphens. The Act's DOCX uses an em dash in headings ("Part 1-Preliminary")
# and en dashes in ranges; all become a plain hyphen. The soft hyphen is deleted.
_DASHES: Final[dict[int, str]] = {
    0x2010: "-",
    0x2011: "-",
    0x2012: "-",
    0x2013: "-",
    0x2014: "-",
    0x2015: "-",
    0x2212: "-",
    0x00AD: "",
}
# Spaces that are not U+0020, including the no-break space the typesetter puts between a
# section number and its heading, plus zero-width characters that carry no meaning.
_SPACES: Final[dict[int, str]] = {
    0x00A0: " ",
    0x2002: " ",
    0x2003: " ",
    0x2007: " ",
    0x2009: " ",
    0x200A: " ",
    0x202F: " ",
    0x205F: " ",
    0x3000: " ",
    0x200B: "",
    0x200C: "",
    0x200D: "",
    0xFEFF: "",
}
_TRANSLATION: Final[dict[int, str]] = {**_QUOTES, **_DASHES, **_SPACES}

# Footnote and endnote reference markers: daggers, pilcrow, section sign, and the
# super/subscript block.
_FOOTNOTE_MARKS: Final = re.compile(
    "["
    + "".join(chr(c) for c in (0x2020, 0x2021, 0x00B6, 0x00A7))
    + chr(0x2070)
    + "-"
    + chr(0x209F)
    + "]"
)

_TRAILING_WS: Final = re.compile(r"[ \t]+$", re.MULTILINE)
_RUNS_OF_SPACE: Final = re.compile(r"[ \t]+")
_BLANK_LINES: Final = re.compile(r"\n{2,}")


def normalise(text: str) -> str:
    """Canonical form of a piece of section text, for hashing and comparison.

    NFKC; quotes, dashes and exotic spaces unified; footnote markers removed; runs of
    whitespace collapsed to a single space **within** a line; trailing spaces stripped;
    blank lines collapsed. Line structure is kept, because a subsection per line is
    meaningful; horizontal whitespace is not.
    """
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(_TRANSLATION)
    text = _FOOTNOTE_MARKS.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _RUNS_OF_SPACE.sub(" ", text)
    text = _TRAILING_WS.sub("", text)
    text = _BLANK_LINES.sub("\n", text)
    return text.strip()


def text_sha(heading: str, body: str) -> str:
    """The content hash of one section, as stored in `act_sections.text_sha`."""
    return hashlib.sha256((normalise(heading) + "\n" + normalise(body)).encode("utf-8")).hexdigest()


__all__ = ["normalise", "text_sha"]
