"""OCR sidecars for the scan/photo tiers (P4.2): written by the production text layer."""

import shutil
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from corpus import generate
from corpus.inject import load_bank
from corpus.oracle import Oracle
from latch.config import Settings
from latch.config.evaluation import EvaluationSettings
from latch.contracts import PageText
from latch.evaluation import sidecars


def test_reader_settings_leave_stub_mode_only_for_the_text_layer() -> None:
    s = Settings()
    stub = s.model_copy(update={"extraction": s.extraction.model_copy(update={"mode": "stub"})})
    assert sidecars.reader_settings(stub).extraction.mode == "replay"
    live = s.model_copy(update={"extraction": s.extraction.model_copy(update={"mode": "live"})})
    assert sidecars.reader_settings(live) is live


@pytest.mark.slow
@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")
async def test_a_scan_sidecar_is_ocr_and_reads_the_lease_back(tmp_path: Path) -> None:
    clean = generate.build_case(3, generate.DEFAULT_SEED, Oracle(), load_bank(), tmp_path)
    scan = generate.build_tier(clean, "scan", tmp_path)
    base = Settings()
    s = base.model_copy(
        update={
            "evaluation": EvaluationSettings(corpus_out=tmp_path),
            "extraction": base.extraction.model_copy(update={"mode": "stub"}),
        }
    )
    written = await sidecars.write_sidecars([scan], s)
    assert written == [sidecars.sidecar_path(tmp_path, scan)]
    pages = TypeAdapter(list[PageText]).validate_json(written[0].read_text(encoding="utf-8"))
    assert pages and all(p.source == "ocr" for p in pages)
    text = "\n".join(p.text for p in pages)
    assert "Bond amount" in text
    assert not await sidecars.write_sidecars([scan], s)  # already there: nothing re-read
