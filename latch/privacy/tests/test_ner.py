"""P8.3 — free-text names: the detector seam, its filters, and corpus recall/precision.

Unit tests use a fake detector, so they need no model. The `slow` tests load Presidio + spaCy
(`en_core_web_sm`, ~17 s) and skip when the privacy group is not installed.

Corpus measurement: every clean and scan case gets additional terms that name its renters in
prose — the case the label lexicon cannot see. Free-text recall counts those names; precision is
the share of NER-only redactions (spans the lexicon did not already make) that cover an injected
name or known PII rather than ordinary lease words.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter

from latch.config import Settings
from latch.contracts import PageText, Word
from latch.privacy.ner import lower_case_words, plausible_name
from latch.privacy.redact import RuleBasedRedactor, detect, layout
from latch.privacy.tests.helpers import page_from_lines

log = logging.getLogger(__name__)
PAGES = TypeAdapter(list[PageText])


class FakeDetector:
    """Returns the spans of the given names wherever they occur."""

    def __init__(self, *names: str) -> None:
        self.names = names

    def find(self, text: str) -> list[tuple[int, int]]:
        return [(m.start(), m.end()) for n in self.names for m in re.finditer(re.escape(n), text)]


def _redact(*lines: str, detector: FakeDetector | None = None) -> str:
    redactor = RuleBasedRedactor(person_detector=detector)
    return redactor.redact([page_from_lines(lines)]).pages[0].text


class TestDetectorSeam:
    def test_a_free_text_name_is_redacted_only_with_a_detector(self) -> None:
        line = "8.2 Alex may keep a cat at the premises."
        assert _redact(line) == line
        assert _redact(line, detector=FakeDetector("Alex")) == (
            "8.2 [PERSON_1] may keep a cat at the premises."
        )

    def test_the_same_person_keeps_one_placeholder(self) -> None:
        out = _redact("Renter's name: Alex Example", "Alex Example may keep a cat.",
                      detector=FakeDetector("Alex Example"))  # fmt: skip
        assert out == "Renter's name: [PERSON_1]\n[PERSON_1] may keep a cat."

    def test_detector_hits_pass_the_money_and_date_guard(self) -> None:
        """A detector that wrongly tags money or a date never removes a lease value."""
        line = "Rent $520.00 per week from 1 March 2024"
        out = _redact(line, detector=FakeDetector("$520.00", "1 March 2024"))
        assert out == line

    def test_detect_takes_the_detector_keyword(self) -> None:
        page = page_from_lines(["Keys are with Kai."])
        lay = layout(page)
        hits = detect(lay, [w.text for w in page.words], person_detector=FakeDetector("Kai"))
        assert [lay.text[h.cs : h.ce] for h in hits] == ["Kai"]


class TestFilters:
    @pytest.mark.parametrize(
        ("text", "span", "expected"),
        [
            ("Alex may keep a cat.", "Alex", "Alex"),
            ("Paid to Jo Citizen.", "Jo Citizen.", "Jo Citizen"),  # trailing punctuation off
            ("Keys are with Kai. Return all keys.", "Keys", None),  # used in lower case
            ("The Rental Provider agrees.", "Rental Provider", None),  # party words
            ("Consumer Affairs Victoria can help.", "Consumer Affairs Victoria", None),
            ("Call 0412 345 678.", "0412", None),  # not a name token
            ("Signed in March.", "March", None),
        ],
    )
    def test_plausible_name(self, text: str, span: str, expected: str | None) -> None:
        start = text.index(span)
        got = plausible_name(text, start, start + len(span), lower_case_words(text))
        assert (text[got[0] : got[1]] if got else None) == expected


class TestFirstNames:
    def test_a_labelled_persons_first_name_is_redacted_when_ner_is_on(self) -> None:
        lines = ("Renter's name: Zane Abbott", "Zane may keep one cat.")
        assert _redact(*lines) == "Renter's name: [PERSON_1]\nZane may keep one cat."
        out = _redact(*lines, detector=FakeDetector())  # the model finds nothing here
        assert out == "Renter's name: [PERSON_1]\n[PERSON_2] may keep one cat."

    def test_not_a_first_name_the_lease_uses_as_a_word(self) -> None:
        from latch.privacy.ner import first_names  # noqa: PLC0415

        text = "Renter's name: Rose Example\nPlant a rose bed. Will Smith will pay."
        assert first_names({"Rose Example", "Will Smith"}, text) == set()
        assert first_names({"Zane Abbott"}, "Zane may keep a cat.") == {"Zane"}


# ---- the real model (slow) -----------------------------------------------------------------


@pytest.fixture(scope="module")
def presidio() -> Any:
    pytest.importorskip("presidio_analyzer")
    pytest.importorskip("en_core_web_sm")
    from latch.privacy.ner import PresidioPersonDetector  # noqa: PLC0415

    return PresidioPersonDetector(min_score=Settings().privacy.ner_min_score)


@pytest.mark.slow
@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("Alex may keep a cat in the backyard.", ["Alex"]),
        ("Dev Dang will pay the water bill.", ["Dev Dang"]),
        ("Keys are with Kai. Return all keys at the end.", ["Kai"]),
        ("The rental provider must give 60 days notice.", []),
        ("Consumer Affairs Victoria can help with disputes.", []),
    ],
)
def test_presidio_finds_free_text_names(presidio: Any, text: str, names: list[str]) -> None:
    assert [text[s:e] for s, e in presidio.find(text)] == names


# A renter named in prose, as additional terms do. {first} / {full} come from the case's PII.
FREE_TEXT_TERMS = (
    "{first} may keep one cat at the premises.",
    "{full} will pay the water usage charges.",
    "The spare keys are held by {first}.",
    "Parking bay 4 is allocated to {full}.",
)


def _names(case: dict[str, Any]) -> list[str]:
    """The case's full names: the PII entries that are two or more capitalised words."""
    return [p for p in case["pii"] if re.fullmatch(r"[A-Z][a-z'\-]+(?: [A-Z][a-z'\-]+)+", p)]


def _with_terms(pages: list[PageText], full: str) -> tuple[list[PageText], list[str]]:
    """The pages with FREE_TEXT_TERMS appended to the last page; the names they inject."""
    first = full.split(maxsplit=1)[0]
    lines = [t.format(first=first, full=full) for t in FREE_TEXT_TERMS]
    last = pages[-1]
    y = max((w.y1 for w in last.words), default=0.5)
    words, text = list(last.words), last.text
    for k, line in enumerate(lines):
        top = min(0.97, y + 0.01 * (k + 1))
        x = 0.1
        for token in line.split():
            words.append(Word(text=token, x0=x, y0=top, x1=x + 0.05, y1=top + 0.008))
            x += 0.06
        text += "\n" + line
    injected = [first, full, first, full]
    return [*pages[:-1], last.model_copy(update={"words": tuple(words), "text": text})], injected


@pytest.mark.slow
def test_corpus_free_text_name_recall_and_precision(presidio: Any, record_property: Any) -> None:
    s = Settings()
    manifest = Path(s.evaluation.manifest_path)
    if not manifest.is_file():
        pytest.skip("no corpus manifest")
    lexicon = RuleBasedRedactor(redact_addresses=True)
    with_ner = RuleBasedRedactor(redact_addresses=True, person_detector=presidio)
    present = redacted = ner_spans = ner_true = 0
    lost: list[str] = []
    cases = 0
    for line in manifest.read_text(encoding="utf-8").splitlines():
        case = json.loads(line)
        sidecar = Path(s.evaluation.corpus_out) / (Path(case["document"]).stem + ".pages.json")
        if case["tier"] not in ("clean", "scan") or not sidecar.is_file() or not _names(case):
            continue
        cases += 1
        pages, injected = _with_terms(
            PAGES.validate_json(sidecar.read_text("utf-8")), _names(case)[0]
        )
        result = with_ner.redact(pages)
        tail_after = result.pages[-1].text.splitlines()[-len(FREE_TEXT_TERMS) :]
        for name, after in zip(injected, tail_after, strict=True):
            present += 1
            if not re.search(rf"\b{re.escape(name)}\b", after):
                redacted += 1
        # Precision: spans only NER made, judged against the case's own PII and names.
        base = {(sp.page, sp.boxes) for sp in lexicon.redact(pages).spans}
        known = {t for p in case["pii"] for t in p.split()} | set(case.get("addresses", []))
        page_text = {p.page: p for p in pages}
        for sp in result.spans:
            if sp.kind != "PERSON" or (sp.page, sp.boxes) in base:
                continue
            ner_spans += 1
            words = [
                w.text
                for w in page_text[sp.page].words
                if any(abs(w.x0 - b.x0) < 1e-6 and abs(w.y0 - b.y0) < 1e-6 for b in sp.boxes)
            ]
            if words and all(w.strip(",.;:") in known for w in words):
                ner_true += 1
        text_before = "\n".join(p.text for p in pages)
        text_after = "\n".join(p.text for p in result.pages)
        for fname, value in case["truth_fields"].items():
            if value and value in text_before and value not in text_after:
                lost.append(f"{case['case_id']}: {fname}")
    recall = redacted / present if present else 1.0
    precision = ner_true / ner_spans if ner_spans else 1.0
    summary = f"recall {recall:.4f} ({redacted}/{present}), precision {precision:.4f} " \
              f"({ner_true}/{ner_spans}), {cases} cases"  # fmt: skip
    record_property("ner_free_text", summary)
    log.warning("free-text names: %s", summary)
    assert cases, "no clean/scan case with a text layer"
    assert not lost, lost[:10]
    assert precision >= 0.9, summary
