"""Temporary synthetic manifests shared by offline batch and replay tests."""

import hashlib
from pathlib import Path

import pytest

from latch.config import Settings
from latch.config.classifier import ClassifierSettings
from latch.config.evaluation import EvaluationSettings
from latch.config.extraction import ExtractionSettings
from latch.config.rules import RulesSettings
from latch.contracts import FIXTURES_DIR

from .metric_cases import BASE


@pytest.fixture
def batch(tmp_path: Path) -> Settings:
    """Three synthetic records sharing a golden PDF, not the actual corpus PDFs."""
    pdf = (FIXTURES_DIR / "lease_sample.pdf").read_bytes()
    cases = []
    for i in range(3):
        document = f"case-{i}.pdf"
        (tmp_path / document).write_bytes(pdf)
        cases.append(
            BASE.model_copy(
                update={
                    "case_id": f"case-{i}",
                    "document": document,
                    "document_sha256": hashlib.sha256(pdf).hexdigest(),
                    "ci_subset": i != 1,
                }
            )
        )
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text("\n".join(c.model_dump_json() for c in cases) + "\n", encoding="utf-8")
    return Settings(
        _env_file=None,
        evaluation=EvaluationSettings(manifest_path=manifest, corpus_out=tmp_path),
        extraction=ExtractionSettings(),
        classifier=ClassifierSettings(),
        rules=RulesSettings(),
    )
