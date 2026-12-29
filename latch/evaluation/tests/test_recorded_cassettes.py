"""The committed clean-tier cassettes (P5.2) replay offline for every clean case and sample."""

from __future__ import annotations

import json
from pathlib import Path

from latch.config.extraction import ExtractionSettings
from latch.evaluation import record
from latch.evaluation.sidecars import load_manifest
from latch.extraction.schema import SCHEMA
from latch.extraction.vlm import ReplayClient

ROOT = Path(__file__).resolve().parents[3]
CASSETTES = ROOT / "latch" / "evaluation" / "fixtures" / "vlm"


async def test_every_clean_case_replays_every_sample() -> None:
    s = ExtractionSettings()
    client = ReplayClient(CASSETTES, record.RECORDED_MODEL_ID, record.RECORDED_PROMPT_VERSION)
    clean = [c for c in load_manifest(ROOT / "corpus" / "manifest.jsonl") if c.tier == "clean"]
    assert len(clean) == 120
    for case in clean:
        for i in range(s.samples):
            out = await client.complete_json(
                images_png=[],
                page_texts=[],
                prompt="",
                schema=SCHEMA,
                temperature=record.RECORDED_TEMPERATURE,
                sample_index=i,
                document_sha256=case.document_sha256,
            )  # CassetteMissing (a failure) if any sample was never recorded
            assert "is_residential_rental_agreement" in out, case.case_id


def test_the_summary_describes_the_committed_recording() -> None:
    summary = json.loads((CASSETTES / record.SUMMARY_NAME).read_text(encoding="utf-8"))
    assert summary["model_id"] == record.RECORDED_MODEL_ID
    assert summary["cases"] == summary["scored"] == 120
