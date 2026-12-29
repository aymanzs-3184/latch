"""P6 — corpus recall: no injected PII survives redaction; the six lease fields all do.

Reads the manifest named by `Settings().evaluation.manifest_path` — `corpus/manifest.jsonl`.
Each case's text layer is read from `<corpus_out>/<document stem>.pages.json`. Privacy may
not import `latch.extraction` (the independence contract), so a case without that file is
not counted, and the test skips if no case has one.

Recall = injected PII strings absent from every redacted page / injected PII strings
present before redaction, per tier. The gate is >= 99 % on `clean` and `scan`
(privacy.md "Done when"); `photo` is reported, not gated.

Addresses (P8.2, D26) are tallied separately from the manifest's `addresses` (the premises):
an address counts as redacted only when its street part (before the first comma) is gone, and
it is gated like PII when `privacy.redact_addresses` is on.

The clean tier's sidecars are the exact text layer the corpus wrote. The scan and photo tiers'
sidecars are what the production reader OCRs from the image-only PDFs
(`python -m latch.evaluation.sidecars`, P4.2); a tier without sidecars is simply not counted.
"""

from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter

from latch.config import Settings
from latch.contracts import FieldName, PageText, RedactionResult
from latch.contracts.ports import Redactor
from latch.privacy import build_redactor
from latch.privacy.patterns import DATE_RE, MONEY_RE

log = logging.getLogger(__name__)

RECALL_GATE = 0.99
GATED_TIERS = ("clean", "scan")
MONTHS = {
    m: i
    for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1
    )
}
PERIOD_WORDS = {"week": r"\bweek", "fortnight": r"\bfortnight", "calendar_month": r"\bmonth"}

PAGES = TypeAdapter(list[PageText])


@dataclass
class Tally:
    present: int = 0
    survived: list[str] = field(default_factory=list)
    cases: int = 0

    @property
    def recall(self) -> float:
        return 1.0 if self.present == 0 else 1 - len(self.survived) / self.present


def _cases() -> list[tuple[dict[str, Any], list[PageText]]]:
    s = Settings()
    manifest = Path(s.evaluation.manifest_path)
    if not manifest.is_file():
        pytest.skip(f"no corpus manifest at {manifest}")
    out: list[tuple[dict[str, Any], list[PageText]]] = []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        case = json.loads(line)
        sidecar = Path(s.evaluation.corpus_out) / (Path(case["document"]).stem + ".pages.json")
        if sidecar.is_file():
            out.append((case, PAGES.validate_json(sidecar.read_text(encoding="utf-8"))))
    if not out:
        pytest.skip("no manifest case has a pages.json text layer")
    return out


def _dates(text: str) -> set[str]:
    found: set[str] = set()
    for m in DATE_RE.finditer(text):
        raw = m.group(0)
        try:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
                found.add(date.fromisoformat(raw).isoformat())
            elif m2 := re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})", raw):
                d, mo, y = (int(g) for g in m2.groups())
                found.add(date(y, mo, d).isoformat())  # Australian: day first
            elif m3 := re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\.?,?\s+(\d{4})", raw):
                d, mon, y = int(m3[1]), MONTHS.get(m3[2][:3].lower()), int(m3[3])
                if mon:
                    found.add(date(y, mon, d).isoformat())
        except ValueError:
            continue
    return found


def _money(text: str) -> set[Decimal]:
    found: set[Decimal] = set()
    for m in MONEY_RE.finditer(text):
        try:
            found.add(Decimal(m.group(0).replace("$", "").replace(",", "").strip()))
        except InvalidOperation:
            continue
    return found


def _field_present(name: FieldName, value: str, text: str) -> bool:
    if name in (FieldName.RENT_AMOUNT, FieldName.BOND_AMOUNT):
        return Decimal(value) in _money(text)
    if name is FieldName.RENT_PERIOD:
        return re.search(PERIOD_WORDS[value], text, re.IGNORECASE) is not None
    return value in _dates(text)


def _measure(
    redactor: Redactor, addresses: dict[str, Tally] | None = None
) -> tuple[dict[str, Tally], list[str]]:
    """Recall per tier, and the lease fields redaction destroyed, over the whole manifest.

    Pass `addresses` to also tally the premises addresses per tier into it.
    """
    tallies: dict[str, Tally] = defaultdict(Tally)
    lost_fields: list[str] = []
    for case, pages in _cases():
        before = "\n".join(p.text for p in pages)
        after = "\n".join(p.text for p in redactor.redact(pages).pages)
        tally = tallies[case["tier"]]
        tally.cases += 1
        if addresses is not None:
            street_tally = addresses.setdefault(case["tier"], Tally())
            street_tally.cases += 1
            for address in case.get("addresses", []):
                street = address.split(",")[0]  # counted redacted only if the street is gone
                if street in before:
                    street_tally.present += 1
                    if street in after:
                        street_tally.survived.append(f"{case['case_id']}: address")
        for pii in case["pii"]:
            if pii in before:  # an OCR'd tier may not contain the string at all
                tally.present += 1
                if pii in after:
                    tally.survived.append(f"{case['case_id']}: {len(pii)}-char {pii[:1]}…")
        for name_s, value in case["truth_fields"].items():
            name = FieldName(name_s)
            if value is None or not _field_present(name, value, before):
                continue  # not printed in a form we can read back; nothing to protect
            if not _field_present(name, value, after):
                lost_fields.append(f"{case['case_id']}: {name.value}")
    return tallies, lost_fields


@pytest.mark.slow
def test_corpus_recall_and_field_survival(record_property: Any) -> None:
    settings = Settings()
    addresses: dict[str, Tally] = {}
    tallies, lost_fields = _measure(build_redactor(settings), addresses)
    summary = {
        tier: f"{t.recall:.4f} ({t.present - len(t.survived)}/{t.present}, {t.cases} cases)"
        for tier, t in sorted(tallies.items())
    }
    record_property("redaction_recall", summary)
    for tier, t in sorted(tallies.items()):
        record_property(f"redaction_recall_{tier}", round(t.recall, 4))
    log.warning("redaction recall by tier: %s", summary)

    assert not lost_fields, f"lease fields destroyed by redaction: {lost_fields[:10]}"
    for tier in GATED_TIERS:
        if tier in tallies:
            t = tallies[tier]
            assert t.recall >= RECALL_GATE, (
                f"{tier}: recall {t.recall:.4f}; leaked {t.survived[:10]}"
            )
    assert any(tier in tallies for tier in GATED_TIERS), "no clean or scan cases in the manifest"

    address_summary = {
        tier: f"{t.recall:.4f} ({t.present - len(t.survived)}/{t.present})"
        for tier, t in sorted(addresses.items())
    }
    record_property("address_recall", address_summary)
    log.warning("address redaction recall by tier: %s", address_summary)
    if settings.privacy.redact_addresses:  # D26: gated like PII once switched on
        for tier in GATED_TIERS:
            if tier in addresses and addresses[tier].present:
                t = addresses[tier]
                assert t.recall >= RECALL_GATE, f"{tier} addresses: {t.recall:.4f}"


class _DoesNothing:
    def redact(self, pages: Sequence[PageText]) -> RedactionResult:
        return RedactionResult(pages=tuple(pages), spans=())

    def paint(self, images_png: Sequence[bytes], result: RedactionResult) -> tuple[bytes, ...]:
        return tuple(images_png)


@pytest.mark.slow
def test_the_recall_check_catches_a_redactor_that_does_nothing() -> None:
    """The gate has to be able to fail: the Phase 0 stub must score far below it."""
    tallies, lost = _measure(_DoesNothing())
    assert lost == []
    assert all(tallies[t].recall < RECALL_GATE for t in GATED_TIERS if t in tallies)
