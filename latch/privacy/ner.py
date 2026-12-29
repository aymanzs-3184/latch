"""Free-text name detection behind `privacy.ner_enabled` (P8.3, D26).

The lexicon in `redact.py` finds a name only next to a label. A name in an additional term
("Alex may keep a cat") needs a statistical recogniser: Presidio's `AnalyzerEngine` over spaCy
`en_core_web_sm`, asked for `PERSON` only.

A small NER model is noisy on a lease ("Keys are with Kai" tags "Keys"), so every span is
filtered before it becomes a detection (`plausible_name`):
- every token must look like part of a name (`patterns.is_name_token`) and must not be a party,
  role or form word (`patterns.NAME_STOPWORDS`, `LEASE_WORDS`);
- a one-word span is dropped when the page also uses that word in lower case ("keys",
  "rose"; words inside email addresses do not count): there it is an ordinary word, and one
  word alone is the weakest evidence;
- a span never crosses a line break (spaCy happily joins "Kai Rossi" and the next line's
  "Dev"), and a street ("Banksia Ave"), a suburb before a state or postcode ("Clayton VIC") or
  a business ("Harbour Lane Realty") is not a person.
The money/date guard in `redact.py` then applies to these hits like any other.

`PersonDetector` is the seam the redactor takes; tests use a fake, so the default test run never
loads the model. Nothing here logs text or spans.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Final, Protocol

from latch.privacy import patterns as P

if TYPE_CHECKING:
    from presidio_analyzer import AnalyzerEngine

log = logging.getLogger(__name__)

SPACY_MODEL: Final = "en_core_web_sm"

# Capitalised words a lease uses as headings or terms, which a small NER model may tag PERSON.
LEASE_WORDS: Final[frozenset[str]] = frozenset(
    {
        "act",
        "agreement",
        "authority",
        "consumer",
        "affairs",
        "victoria",
        "vcat",
        "rtba",
        "tribunal",
        "keys",
        "key",
        "pets",
        "pet",
        "smoking",
        "water",
        "gas",
        "electricity",
        "repairs",
        "urgent",
        "notice",
        "schedule",
        "part",
        "section",
        "form",
        "residential",
        "tenancies",
        "provider",
        "owner",
        "manager",
        "director",
        "housing",
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
    }
)
_LOWER_WORD: Final = re.compile(r"(?<![\w'])[a-z][a-z'\-]+(?![\w'])")
# Last words of a street name or a business name: such a span is a place or a firm.
NOT_A_PERSON_LAST: Final[frozenset[str]] = frozenset(
    {
        "ave", "avenue", "st", "street", "rd", "road", "pde", "parade", "gr", "grove", "ct",
        "court", "cres", "crescent", "dr", "drive", "hwy", "highway", "lane", "ln", "pl",
        "place", "tce", "terrace", "way", "blvd", "boulevard", "cl", "close",
        "realty", "realestate", "estate", "agency", "agents", "property", "properties",
        "group", "pty", "ltd", "limited", "inc", "co", "bank", "council", "university",
    }
)  # fmt: skip
# A suburb: the span is followed by a state abbreviation or a postcode.
_PLACE_AFTER: Final = re.compile(r"^[ ,]*(?:VIC|NSW|QLD|SA|WA|TAS|NT|ACT|\d{4})\b", re.IGNORECASE)


class PersonDetector(Protocol):
    """Finds personal names in free text; returns character ranges [start, end)."""

    def find(self, text: str) -> list[tuple[int, int]]: ...


def lower_case_words(text: str) -> frozenset[str]:
    """Words the text uses in lower case somewhere ("keys" in "return all keys").

    Email addresses are removed first: "dev.dang@example.com" does not make "Dev" a word.
    """
    return frozenset(_LOWER_WORD.findall(P.EMAIL_RE.sub(" ", text)))


def plausible_names(
    text: str, start: int, end: int, common: frozenset[str]
) -> list[tuple[int, int]]:
    """The parts of an NER span, one per line, that can be personal names."""
    out: list[tuple[int, int]] = []
    pos = start
    for part in text[start:end].split("\n"):
        if (span := plausible_name(text, pos, pos + len(part), common)) is not None:
            out.append(span)
        pos += len(part) + 1
    return out


def plausible_name(
    text: str, start: int, end: int, common: frozenset[str]
) -> tuple[int, int] | None:
    """The span (on one line) trimmed of edge punctuation, if it can be a personal name."""
    raw = text[start:end]
    lead = len(raw) - len(raw.lstrip(P.EDGE_PUNCT + " "))
    trail = len(raw) - len(raw.rstrip(P.EDGE_PUNCT + " "))
    start, end = start + lead, end - trail
    tokens = text[start:end].split()
    if not tokens or len(tokens) > P.MAX_NAME_TOKENS:
        return None
    for token in tokens:
        bare = token.strip(P.EDGE_PUNCT).lower()
        if not P.is_name_token(token) or bare in P.NAME_STOPWORDS or bare in LEASE_WORDS:
            return None
    if len(tokens) == 1 and tokens[0].lower() in common:
        return None
    if tokens[-1].strip(P.EDGE_PUNCT).lower() in NOT_A_PERSON_LAST:
        return None
    if _PLACE_AFTER.match(text[end : end + 12]):
        return None
    return start, end


class PresidioPersonDetector:
    """`PersonDetector` over Presidio + spaCy `en_core_web_sm` (loaded once per process)."""

    _engine: AnalyzerEngine | None = None

    def __init__(self, min_score: float = 0.6) -> None:
        self._min_score = min_score
        self._load()

    @classmethod
    def _load(cls) -> AnalyzerEngine:
        if cls._engine is None:
            # Imported here: only a redactor with ner_enabled needs spaCy (~17 s to load).
            from presidio_analyzer import AnalyzerEngine  # noqa: PLC0415
            from presidio_analyzer.nlp_engine import NlpEngineProvider  # noqa: PLC0415

            logging.getLogger("presidio-analyzer").setLevel(logging.ERROR)
            config = {
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": "en", "model_name": SPACY_MODEL}],
            }
            nlp = NlpEngineProvider(nlp_configuration=config).create_engine()
            cls._engine = AnalyzerEngine(nlp_engine=nlp, supported_languages=["en"])
            log.info("ner model loaded", extra={"model": SPACY_MODEL})
        return cls._engine

    def find(self, text: str) -> list[tuple[int, int]]:
        """Filtered PERSON spans in `text` (see the module docstring)."""
        if not text.strip():
            return []
        # One call per page. Analysing each line on its own as well found 1 % more names on
        # the corpus at three times the cost (2026-10-18), so it is not done.
        results = self._load().analyze(text=text, entities=["PERSON"], language="en")
        common = lower_case_words(text)
        spans: set[tuple[int, int]] = set()
        for r in results:
            if r.score >= self._min_score:
                spans.update(plausible_names(text, r.start, r.end, common))
        return sorted(spans)


def first_names(full_names: set[str], document_text: str) -> set[str]:
    """First names of labelled people that are safe to redact on their own.

    With NER on, "Zane may keep a cat" should lose "Zane" when "Zane Abbott" is labelled
    elsewhere, even if the small model misses it. A first name is kept out when the document
    uses it in lower case ("Will", "Rose") or it is a lease word, as for NER spans.
    """
    common = lower_case_words(document_text)
    out: set[str] = set()
    for name in full_names:
        first = name.split()[0]
        if plausible_name(first, 0, len(first), common) == (0, len(first)):
            out.add(first)
    return out


__all__ = [
    "LEASE_WORDS",
    "PersonDetector",
    "PresidioPersonDetector",
    "lower_case_words",
    "plausible_name",
    "plausible_names",
]
