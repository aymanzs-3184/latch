"""RuleBasedRedactor — detect personal information on the word stream and replace it.

See docs/plans/privacy.md "What gets redacted" and "redact.py".

How one page is handled:

1. **Layout.** The page's words are laid end to end with the separator that follows each one
   (" " inside a line, "\\n" between lines — the rule `latch/extraction/text_layer.py` uses).
   The separators are read off `PageText.text` itself, so the rebuilt text is exactly the
   text the reader produced; only if the two disagree does it fall back to grouping words
   by their top edge, as the text layer does.
2. **Detect** on that text with the patterns in `patterns.py`. Each match is a character
   range, which maps back onto whole words.
3. **Guard.** Words that read as money, or as a date outside a date-of-birth context, are
   taken out of every detection: the six lease fields must survive untouched.
4. **Resolve overlaps** — the longest detection wins; ties by `PRIORITY`.
5. **Replace** each detection's words with one placeholder word whose box is the union of
   theirs. Punctuation at the edges ("Sample," -> "[PERSON_1],") stays outside it.

Nothing here logs or returns an original value. `RedactionSpan` carries the placeholder and
the word boxes only.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING, ClassVar, Final, NamedTuple

from latch.contracts import BBox, PageText, RedactionResult, RedactionSpan, Word
from latch.privacy import patterns as P
from latch.privacy.patterns import Kind
from latch.privacy.placeholders import Placeholders

if TYPE_CHECKING:
    from latch.privacy.ner import PersonDetector

log = logging.getLogger(__name__)

# Words whose tops differ by less than this share a line — text_layer.py's _LINE_TOL. Used
# only when `PageText.text` cannot be aligned with the words.
LINE_TOL: Final = 0.006


class Hit(NamedTuple):
    """One detection: words [a, b) of a page, whose value is characters [cs, ce)."""

    kind: Kind
    a: int
    b: int
    cs: int
    ce: int


@dataclass(frozen=True, slots=True)
class Layout:
    """One page's words laid out as text, with every word's character range."""

    text: str
    starts: tuple[int, ...]
    ends: tuple[int, ...]
    seps: tuple[str, ...]  # the separator AFTER each word; "" after the last
    lines: tuple[int, ...]  # line number of each word, from 0
    x0s: tuple[float, ...] = ()  # each word's left and right edge, as a fraction of page width
    x1s: tuple[float, ...] = ()

    def words_in(self, start: int, end: int) -> tuple[int, int] | None:
        """The word range [a, b) overlapping characters [start, end), or None."""
        idx = [
            i
            for i, (s, e) in enumerate(zip(self.starts, self.ends, strict=True))
            if s < end and e > start
        ]
        return (idx[0], idx[-1] + 1) if idx else None

    def first_word_at_or_after(self, pos: int) -> int | None:
        """The first word that starts at or after character `pos`."""
        return next((i for i, s in enumerate(self.starts) if s >= pos), None)

    def line_words(self, line: int) -> list[int]:
        return [i for i, ln in enumerate(self.lines) if ln == line]

    def cells(self, line: int) -> list[list[int]]:
        """A line's words split into table cells at every gap wider than `CELL_GAP`."""
        out: list[list[int]] = []
        for i in self.line_words(line):
            if out and self.x0s[i] - self.x1s[out[-1][-1]] <= P.CELL_GAP:
                out[-1].append(i)
            else:
                out.append([i])
        return out


def rejoin(texts: Sequence[str], seps: Sequence[str]) -> str:
    """Words joined with their separators — the inverse of `layout`."""
    return "".join(t + s for t, s in zip(texts, seps, strict=True))


def layout(page: PageText) -> Layout:
    """Lay out `page.words`, taking line breaks from `page.text` (see the module docstring)."""
    words = page.words
    seps = _seps_from_text(page.text, words) or _seps_from_boxes(words)
    starts: list[int] = []
    ends: list[int] = []
    lines: list[int] = []
    pos, line = 0, 0
    for w, sep in zip(words, seps, strict=True):
        starts.append(pos)
        pos += len(w.text)
        ends.append(pos)
        lines.append(line)
        pos += len(sep)
        line += sep.count("\n")
    return Layout(
        rejoin([w.text for w in words], seps),
        tuple(starts),
        tuple(ends),
        tuple(seps),
        tuple(lines),
        tuple(w.x0 for w in words),
        tuple(w.x1 for w in words),
    )


def _seps_from_text(text: str, words: Sequence[Word]) -> list[str] | None:
    """The separator after each word, read from `text`; None if text and words disagree."""
    seps: list[str] = []
    pos = 0
    for k, w in enumerate(words):
        at = text.find(w.text, pos)
        if at < 0 or text[pos:at].strip():
            return None
        if k:
            seps.append("\n" if "\n" in text[pos:at] else " ")
        pos = at + len(w.text)
    if text[pos:].strip():
        return None
    return [*seps, ""] if words else []


def _seps_from_boxes(words: Sequence[Word]) -> list[str]:
    """Fallback: a new line wherever a word's top leaves its line's first word by LINE_TOL."""
    seps: list[str] = []
    line_top = words[0].y0 if words else 0.0
    for w in words[1:]:
        if abs(w.y0 - line_top) < LINE_TOL:
            seps.append(" ")
        else:
            seps.append("\n")
            line_top = w.y0
    return [*seps, ""] if words else []


# ---- detection -------------------------------------------------------------------------


def detect(
    lay: Layout,
    texts: Sequence[str],
    *,
    addresses: bool = False,
    known_names: Iterable[str] = (),
    known_addresses: Iterable[str] = (),
    person_detector: PersonDetector | None = None,
) -> list[Hit]:
    """Every detection on one page: guarded, overlap-resolved, sorted by first word.

    `known_names` / `known_addresses` are values a label found elsewhere in the same document;
    every other place they occur is redacted too (see `_known_hits`). `person_detector` adds
    free-text names (NER, `ner.py`); its hits pass the same money/date guard as every other.
    """
    hits: list[Hit] = []
    hits += _regex_hits(lay, P.EMAIL_RE, "EMAIL")
    hits += _regex_hits(lay, P.PHONE_RE, "PHONE")
    hits += _gated_hits(lay, P.PASSPORT_RE, P.PASSPORT_TRIGGER_RE, "PASSPORT")
    hits += _gated_hits(lay, P.VISA_RE, P.VISA_TRIGGER_RE, "VISA")
    hits += _dob_hits(lay)
    hits += _person_hits(lay, texts)
    hits += _known_hits(lay, known_names, "PERSON")
    if person_detector is not None:
        hits += [h for s, e in person_detector.find(lay.text) if (h := _hit(lay, "PERSON", s, e))]
    if addresses:
        hits += _address_hits(lay, texts)
        hits += _known_hits(lay, known_addresses, "ADDRESS")
    return _resolve(_guard(lay, hits))


# A name found next to a label is redacted wherever else it appears, but only a full name: one
# word ("Alex") is too likely to be an ordinary word somewhere else in the lease.
MIN_PROPAGATED_TOKENS: Final = 2
# Likewise an address, but only one with a number and a street ("12 Sample St"), never a word.
MIN_PROPAGATED_ADDRESS_TOKENS: Final = 3


def labelled_names(lay: Layout, texts: Sequence[str]) -> set[str]:
    """The names a label introduces on this page, as printed (two words or more)."""
    return {
        lay.text[h.cs : h.ce]
        for h in _person_hits(lay, texts)
        if len(lay.text[h.cs : h.ce].split()) >= MIN_PROPAGATED_TOKENS
    }


def labelled_addresses(lay: Layout, texts: Sequence[str]) -> set[str]:
    """The addresses a label introduces on this page, as printed (three words or more)."""
    return {
        lay.text[h.cs : h.ce]
        for h in _address_hits(lay, texts)
        if len(lay.text[h.cs : h.ce].split()) >= MIN_PROPAGATED_ADDRESS_TOKENS
    }


def _known_hits(lay: Layout, values: Iterable[str], kind: Kind) -> list[Hit]:
    """Unlabelled repeats of values a label found elsewhere in the document.

    Needed on scans and photos: OCR reads a two-column form cell by cell, so "Name:" and
    "Alex Example" can land on different lines, and a colon can come back as anything. The
    same person (or premises) is usually labelled properly somewhere else (the parties block,
    the signatures), and once found there the value is personal information on every page.
    """
    out: list[Hit] = []
    for value in values:
        pattern = r"(?<!\w)" + r"\s+".join(re.escape(t) for t in value.split()) + r"(?!\w)"
        for m in re.finditer(pattern, lay.text, re.IGNORECASE):
            if (h := _hit(lay, kind, m.start(), m.end())) is not None:
                out.append(h)
    return out


def _hit(lay: Layout, kind: Kind, cs: int, ce: int) -> Hit | None:
    span = lay.words_in(cs, ce)
    return Hit(kind, span[0], span[1], cs, ce) if span else None


def _word_hit(lay: Layout, texts: Sequence[str], kind: Kind, a: int, b: int) -> Hit:
    """A hit made of whole words, minus the punctuation at its two edges."""
    first, last = texts[a], texts[b - 1]
    cs = lay.starts[a] + len(first) - len(first.lstrip(P.EDGE_PUNCT))
    ce = lay.ends[b - 1] - (len(last) - len(last.rstrip(P.EDGE_PUNCT)))
    return Hit(kind, a, b, cs, max(cs, ce))


def _regex_hits(lay: Layout, pattern: re.Pattern[str], kind: Kind) -> list[Hit]:
    return [h for m in pattern.finditer(lay.text) if (h := _hit(lay, kind, m.start(), m.end()))]


def _gated_hits(
    lay: Layout, pattern: re.Pattern[str], trigger: re.Pattern[str], kind: Kind
) -> list[Hit]:
    """`pattern` matches that sit within CONTEXT_TOKENS words of a `trigger` word."""
    triggers = [s for m in trigger.finditer(lay.text) if (s := lay.words_in(m.start(), m.end()))]
    return [
        h
        for h in _regex_hits(lay, pattern, kind)
        if any(
            (ta <= h.a and h.a - (tb - 1) <= P.CONTEXT_TOKENS)
            or (ta >= h.b and ta - (h.b - 1) <= P.CONTEXT_TOKENS)
            or (ta < h.b and tb > h.a)
            for ta, tb in triggers
        )
    ]


def _dob_hits(lay: Layout) -> list[Hit]:
    """A date within CONTEXT_TOKENS words *after* "date of birth" / "DOB" / "born"."""
    out: list[Hit] = []
    for t in P.DOB_TRIGGER_RE.finditer(lay.text):
        trig = lay.words_in(t.start(), t.end())
        if trig is None:
            continue
        for m in P.DATE_RE.finditer(lay.text, t.end()):
            h = _hit(lay, "DOB", m.start(), m.end())
            if h and h.a - (trig[1] - 1) <= P.CONTEXT_TOKENS:
                out.append(h)
            break  # only the first date after the trigger
    return out


def _person_hits(lay: Layout, texts: Sequence[str]) -> list[Hit]:
    """Names that follow a label: on the label's own line, or alone on the next line.
    Also names in a table row's value cell, and names with their role printed underneath."""
    out: list[Hit] = []
    for pattern, may_wrap in ((P.NAME_LABEL_RE, True), (P.ROLE_LABEL_RE, False)):
        for m in pattern.finditer(lay.text):
            label = lay.words_in(m.start(), m.start() + 1)
            if label is None:
                continue
            value = _value_words(lay, texts, lay.lines[label[0]], m.end(), may_wrap=may_wrap)
            out.extend(_word_hit(lay, texts, "PERSON", a, b) for a, b in _names(value, texts))
    values = [
        *_cell_values(lay, texts, P.PERSON_CELL_RE),
        *_cell_values(lay, texts, P.ROLE_BELOW_RE),  # "Provider and service" | "Alex Finley"
        *_names_after_roles(lay, texts),
        *_names_above_roles(lay, texts),
    ]
    for value in values:
        out.extend(_word_hit(lay, texts, "PERSON", a, b) for a, b in _names(value, texts))
    return out


def _names_after_roles(lay: Layout, texts: Sequence[str]) -> list[list[int]]:
    """A line that is a role and then only a name, with no colon or gap between them:
    "Renter Casey Rowan", "Provider and service contact Harper Sloan"."""
    out: list[list[int]] = []
    for line in sorted(set(lay.lines)):
        words = lay.line_words(line)
        # The role is the first word or few; the shortest split that leaves a name wins.
        for k in range(1, len(words) - P.MIN_NAME_TOKENS_ABOVE_ROLE + 1):
            role, name = words[:k], words[k:]
            if not P.ROLE_BELOW_RE.match(" ".join(texts[i] for i in role)):
                continue  # "Rental" alone is not a role, "Rental provider" is
            if len(name) <= P.MAX_NAME_TOKENS and all(P.is_name_token(texts[i]) for i in name):
                out.append(name)
                break
    return out


def _cell_values(lay: Layout, texts: Sequence[str], label: re.Pattern[str]) -> list[list[int]]:
    """The value cell of every table row whose label cell matches `label`.

    A table row comes out of the text layer as one line, "Tenant Samantha Cruz", with no
    colon; only the wide gap between the cells says where the label ends. Pages without
    word positions (`x0s` empty) have no cells.
    """
    if not lay.x0s:
        return []
    out: list[list[int]] = []
    for line in sorted(set(lay.lines)):
        cells = lay.cells(line)
        for cell, value in pairwise(cells):
            if label.match(" ".join(texts[i] for i in cell)):
                out.append(value)
    return out


def _names_above_roles(lay: Layout, texts: Sequence[str]) -> list[list[int]]:
    """A line that is only a name, with a line under it that is only a role:
    "Jordan Avery" / "Renter". A parties block laid out as cards prints people this way."""
    out: list[list[int]] = []
    for line in sorted(set(lay.lines)):
        role = lay.line_words(line)
        if not role or not P.ROLE_BELOW_RE.match(" ".join(texts[i] for i in role)):
            continue
        name = lay.line_words(line - 1)
        if P.MIN_NAME_TOKENS_ABOVE_ROLE <= len(name) <= P.MAX_NAME_TOKENS and all(
            P.is_name_token(texts[i]) for i in name
        ):
            out.append(name)
    return out


def _value_words(
    lay: Layout, texts: Sequence[str], label_line: int, label_end: int, *, may_wrap: bool
) -> list[int]:
    """The words a label's value occupies: the rest of the label's line, or (for a label
    that ends its line) the next line when that line is nothing but a name.

    `label_line` comes from where the label *starts*: the label pattern's trailing `\\s*`
    may run past the newline, so its end can already sit on the next line.
    """
    first = lay.first_word_at_or_after(label_end)
    if first is None:
        return []
    if lay.lines[first] == label_line:
        return [i for i in lay.line_words(label_line) if i >= first]
    if not may_wrap or lay.lines[first] != label_line + 1:
        return []
    nxt = lay.line_words(label_line + 1)
    looks_like_a_name = len(nxt) <= P.MAX_NAME_TOKENS and all(
        P.is_name_token(texts[i]) or texts[i].lower() in P.NAME_JOINERS for i in nxt
    )
    return nxt if looks_like_a_name else []


def _names(candidates: Sequence[int], texts: Sequence[str]) -> list[tuple[int, int]]:
    """Split a label's value into the people it names: "June Rossi and Arjun Smith" -> two."""
    spans: list[list[int]] = []
    cur: list[int] = []
    for i in candidates:
        tok = texts[i]
        if tok.lower() in P.NAME_JOINERS:
            if not cur:
                break
            spans.append(cur)
            cur = []
            continue
        if not P.is_name_token(tok) or len(cur) >= P.MAX_NAME_TOKENS:
            break
        cur.append(i)
        if tok.rstrip(")").endswith((",", ";")):
            break
    if cur:
        spans.append(cur)
    return [
        (s[0], s[-1] + 1)
        for s in spans
        if any(texts[i].strip(P.EDGE_PUNCT)[:1].isupper() for i in s)
    ]


def _address_hits(lay: Layout, texts: Sequence[str]) -> list[Hit]:
    """The rest of a label's line; or, for a label that ends its line (a form cell), the next
    line when that line reads as an address (`ADDRESS_LINE_RE`)."""
    out: list[Hit] = []
    for m in P.ADDRESS_LABEL_RE.finditer(lay.text):
        label = lay.words_in(m.start(), m.start() + 1)
        first = lay.first_word_at_or_after(m.end())
        if label is None or first is None:
            continue
        label_line = lay.lines[label[0]]
        words: list[int] = []
        if lay.lines[first] == label_line:
            words = [i for i in lay.line_words(label_line) if i >= first]
        elif lay.lines[first] == label_line + 1:
            nxt = lay.line_words(label_line + 1)
            if P.ADDRESS_LINE_RE.search(" ".join(texts[i] for i in nxt)):
                words = nxt
        if words:
            out.append(_word_hit(lay, texts, "ADDRESS", words[0], words[-1] + 1))
    # A table row with no colon: "Property | 27/88 La Trobe St".
    for value in _cell_values(lay, texts, P.ADDRESS_CELL_RE):
        out.append(_word_hit(lay, texts, "ADDRESS", value[0], value[-1] + 1))
    for words in [*_addresses_after_labels(lay, texts), *_party_addresses(lay, texts)]:
        out.append(_word_hit(lay, texts, "ADDRESS", words[0], words[-1] + 1))
    return out


def _addresses_after_labels(lay: Layout, texts: Sequence[str]) -> list[list[int]]:
    """A line that is an address label and then a whole address, with no colon or gap:
    "Premises 16 Alderleaf Court, Carnegie VIC 3163"."""
    out: list[list[int]] = []
    for line in sorted(set(lay.lines)):
        words = lay.line_words(line)
        for k in range(1, min(len(words), 4)):
            label, value = words[:k], words[k:]
            if P.ADDRESS_CELL_RE.match(" ".join(texts[i] for i in label)) and _is_full_address(
                value, texts
            ):
                out.append(value)
                break
    return out


def _party_addresses(lay: Layout, texts: Sequence[str]) -> list[list[int]]:
    """A person's own address printed beside their name.

    - The rest of the name's line after its comma, when it reads as an address:
      "Rental Provider: Alex Example, 12 Oak Ave, Carlton VIC 3053".
    - The line under the name, or under the role in a card ("Alex Example" / "Renter" /
      "PO Box 201, Clayton VIC 3168"), or that line's last cell, when it is a whole address.
    """
    out: list[list[int]] = []
    for h in _person_hits(lay, texts):
        line = lay.lines[h.b - 1]
        rest = [i for i in lay.line_words(line) if i >= h.b]
        if rest:
            joined = " ".join(texts[i] for i in rest)
            if texts[h.b - 1].endswith(",") and P.ADDRESS_LINE_RE.search(joined):
                out.append(rest)
            continue
        below = line + 1
        if P.ROLE_BELOW_RE.match(" ".join(texts[i] for i in lay.line_words(below))):
            below += 1
        candidates = [lay.line_words(below)]
        if lay.x0s:
            candidates += lay.cells(below)[-1:]  # "contact" | "PO Box 205, Burwood VIC 3125"
        # The whole line first; its last cell only when the line has a label cell in front.
        found = next((c for c in candidates if c and _is_full_address(c, texts)), None)
        if found is not None:
            out.append(found)
    return out


def _is_full_address(words: Sequence[int], texts: Sequence[str]) -> bool:
    return bool(P.ADDRESS_FULL_RE.match(" ".join(texts[i] for i in words)))


def _guard(lay: Layout, hits: Iterable[Hit]) -> list[Hit]:
    """Take money, and dates outside a DOB detection, out of every hit (privacy.md)."""
    money = [(m.start(), m.end()) for m in P.MONEY_RE.finditer(lay.text)]
    dates = [(m.start(), m.end()) for m in P.DATE_RE.finditer(lay.text)]
    out: list[Hit] = []
    for h in hits:
        protected = money if h.kind == "DOB" else money + dates
        keep = [
            i
            for i in range(h.a, h.b)
            if not any(s < lay.ends[i] and e > lay.starts[i] for s, e in protected)
        ]
        # Split what is left into contiguous runs, each keeping its share of the value.
        runs: list[list[int]] = []
        for i in keep:
            if runs and i == runs[-1][-1] + 1:
                runs[-1].append(i)
            else:
                runs.append([i])
        for run in runs:
            cs = max(h.cs, lay.starts[run[0]])
            ce = min(h.ce, lay.ends[run[-1]])
            if ce > cs:
                out.append(Hit(h.kind, run[0], run[-1] + 1, cs, ce))
    return out


def _resolve(hits: Iterable[Hit]) -> list[Hit]:
    """Non-overlapping, sorted: the longest detection wins, ties by PRIORITY."""
    ranked = sorted(set(hits), key=lambda h: (-(h.b - h.a), P.PRIORITY.index(h.kind), h.a))
    taken: list[Hit] = []
    for h in ranked:
        if all(h.b <= t.a or h.a >= t.b for t in taken):
            taken.append(h)
    return sorted(taken, key=lambda h: h.a)


# ---- replacement -----------------------------------------------------------------------


def _clamp(v: float) -> float:
    return min(max(v, 0.0), 1.0)


def _bbox(w: Word, page: int) -> BBox:
    x0, x1 = sorted((_clamp(w.x0), _clamp(w.x1)))
    y0, y1 = sorted((_clamp(w.y0), _clamp(w.y1)))
    return BBox(page=page, x0=x0, y0=y0, x1=x1, y1=y1)


def _edges(lay: Layout, h: Hit) -> tuple[str, str]:
    """The parts of the hit's first and last words that lie outside the detected value:
    "(alex@x.com)," keeps "(" and "),", while "(03) 9123 4567" keeps nothing — the bracket
    belongs to the number."""
    lead = lay.text[lay.starts[h.a] : max(lay.starts[h.a], h.cs)]
    trail = lay.text[min(lay.ends[h.b - 1], h.ce) : lay.ends[h.b - 1]]
    return lead, trail


class RuleBasedRedactor:
    """Implements `ports.Redactor`. Regex-first and label-anchored (privacy.md)."""

    IS_STUB: ClassVar[bool] = False

    def __init__(
        self,
        *,
        redact_addresses: bool = False,
        pad_px: int = 2,
        person_detector: PersonDetector | None = None,
    ) -> None:
        self._addresses = redact_addresses
        self._pad_px = pad_px
        self._person_detector = person_detector

    def redact(self, pages: Sequence[PageText]) -> RedactionResult:
        """Placeholder-substituted pages plus one span per detection (never the original)."""
        numbering = Placeholders()  # in memory only; the map is never persisted
        out_pages: list[PageText] = []
        spans: list[RedactionSpan] = []
        # Pass 1: every name a label introduces anywhere in the document (memory only).
        known: set[str] = set()
        known_addresses: set[str] = set()
        for page in pages:
            if page.words:
                lay, texts = layout(page), [w.text for w in page.words]
                known |= labelled_names(lay, texts)
                if self._addresses:
                    known_addresses |= labelled_addresses(lay, texts)
        if self._person_detector is not None:  # free-text names on: their first names too
            from latch.privacy.ner import first_names  # noqa: PLC0415 - avoids an import cycle

            known |= first_names(known, "\n".join(p.text for p in pages))
        for page in pages:
            if not page.words:
                out_pages.append(page)
                continue
            lay = layout(page)
            texts = [w.text for w in page.words]
            hits = detect(
                lay,
                texts,
                addresses=self._addresses,
                known_names=sorted(known),
                known_addresses=sorted(known_addresses),
                person_detector=self._person_detector,
            )
            if not hits:
                out_pages.append(page)
                continue
            # Number in reading order, then replace back to front so indices stay valid.
            names = [numbering.get(h.kind, lay.text[h.cs : h.ce]) for h in hits]
            words = list(page.words)
            seps = list(lay.seps)
            for h, placeholder in zip(reversed(hits), reversed(names), strict=True):
                covered = words[h.a : h.b]
                lead, trail = _edges(lay, h)
                spans.append(
                    RedactionSpan(
                        kind=h.kind,
                        placeholder=placeholder,
                        page=page.page,
                        boxes=tuple(_bbox(w, page.page) for w in covered),
                    )
                )
                words[h.a : h.b] = [
                    Word(
                        text=f"{lead}{placeholder}{trail}",
                        x0=min(w.x0 for w in covered),
                        y0=min(w.y0 for w in covered),
                        x1=max(w.x1 for w in covered),
                        y1=max(w.y1 for w in covered),
                        # Keep the segmenter's layout hints (contract 1.3.0)
                        bold=all(w.bold for w in covered),
                        paragraph=covered[0].paragraph,
                    )
                ]
                seps[h.a : h.b] = [seps[h.b - 1]]
            out_pages.append(
                page.model_copy(
                    update={"words": tuple(words), "text": rejoin([w.text for w in words], seps)}
                )
            )
        log.info("redacted %d spans over %d pages", len(spans), len(pages))
        return RedactionResult(pages=tuple(out_pages), spans=tuple(sorted(spans, key=_span_key)))

    def paint(self, images_png: Sequence[bytes], result: RedactionResult) -> tuple[bytes, ...]:
        """Black boxes over every span on the page images (see `paint.py`)."""
        # Imported here, not at the top: `api` imports latch.privacy for purge and must not
        # need Pillow, which only the worker (the one caller of paint) installs.
        from latch.privacy.paint import paint  # noqa: PLC0415

        return paint(images_png, result, pad_px=self._pad_px)


def _span_key(s: RedactionSpan) -> tuple[int, float, float, str]:
    first = s.boxes[0]
    return (s.page, first.y0, first.x0, s.placeholder)


__all__ = [
    "Layout",
    "RuleBasedRedactor",
    "detect",
    "labelled_addresses",
    "labelled_names",
    "layout",
    "rejoin",
]
