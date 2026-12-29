"""Controlled-sensor regression tests over the committed CI answer key and real engine.

These deliberately use golden fixture PDFs/stub reading plus truth-field sensors,
not genuine model recordings. They establish rule-regression detection only, never
release/model performance. The release gate separately refuses these declared stubs.
"""

import hashlib
import shutil
from collections.abc import Sequence
from pathlib import Path
from uuid import uuid5

import pytest

from corpus.schema import ManifestCase
from latch import classifier, extraction, privacy, rules
from latch.config import Settings
from latch.config.evaluation import EvaluationSettings
from latch.config.extraction import ExtractionSettings
from latch.config.rules import RulesSettings
from latch.contracts import DocumentRef, ExtractedField, LeaseExtraction, PageText
from latch.evaluation import gate
from latch.evaluation.harness import load_manifest, run_cases, select_cases
from latch.evaluation.metrics import compute_metrics
from latch.evaluation.report import build_report
from latch.evaluation.runner import NAMESPACE, CaseResult, Components

from .metric_cases import ROOT
from .test_runner import PDF


class TruthSensor:
    """Controlled extraction for isolating rule outcomes; always declared a stub."""

    IS_STUB = True
    model_id = "stub-truth-sensor-test"
    prompt_version = "extract_v1"

    def __init__(self, cases: Sequence[ManifestCase]) -> None:
        self.cases = {uuid5(NAMESPACE, c.case_id): c for c in cases}

    async def extract(
        self, doc: DocumentRef, images: Sequence[bytes], pages: Sequence[PageText]
    ) -> LeaseExtraction:
        return LeaseExtraction(
            document_id=doc.document_id, model_id=self.model_id, prompt_version=self.prompt_version,
            fields={n: ExtractedField(name=n,value=v,confidence=1.0,source="model")
                    for n,v in self.cases[doc.document_id].truth_fields.items()},
        )  # fmt: skip


@pytest.fixture
def controlled_corpus(tmp_path: Path) -> tuple[Settings, tuple[ManifestCase, ...]]:
    # Every case gets the same golden PDF, so the scan/photo copies would only repeat the
    # clean ones: the 60 clean-tier CI leases are the control.
    ci = select_cases(load_manifest(ROOT / "corpus/manifest.jsonl").cases, "ci")
    source = tuple(c for c in ci if c.tier == "clean")
    out = tmp_path / "corpus"
    out.mkdir()
    (out / "golden.pdf").write_bytes(PDF)
    cases = tuple(
        c.model_copy(
            update={"document": "golden.pdf", "document_sha256": hashlib.sha256(PDF).hexdigest()}
        )
        for c in source
    )
    settings = Settings(
        _env_file=None, evaluation=EvaluationSettings(corpus_out=out),
        extraction=ExtractionSettings(mode="stub"),
        rules=RulesSettings(pack_dir=ROOT / "latch/rules/pack"),
    )  # fmt: skip
    return settings, cases


async def controlled_run(
    settings: Settings, cases: Sequence[ManifestCase]
) -> tuple[CaseResult, ...]:
    ports = Components(
        extraction.build_text_layer(settings), privacy.build_redactor(settings), TruthSensor(cases),
        extraction.build_segmenter(settings), classifier.build_classifier(settings),
        rules.build_engine(settings),
    )  # fmt: skip
    results = await run_cases(cases, ports, settings)
    assert len(results) == 60 and all(r.error is None for r in results)
    return results


def copied_pack(tmp_path: Path, filename: str, before: str, after: str) -> Path:
    target = tmp_path / "mutated-pack"
    shutil.copytree(ROOT / "latch/rules/pack", target)
    path = target / filename
    content = path.read_text(encoding="utf-8")
    assert content.count(before) == 1
    path.write_text(content.replace(before, after), encoding="utf-8")
    return target


@pytest.mark.slow
async def test_negative_bond_tolerance_is_caught_on_ci_subset(controlled_corpus, tmp_path):
    settings, cases = controlled_corpus
    good = await controlled_run(settings, cases)
    path = copied_pack(
        tmp_path, "vic.bond.maximum.v3.yaml", 'tolerance: "10.00"', 'tolerance: "-50.00"'
    )
    mutated = settings.model_copy(
        update={"rules": settings.rules.model_copy(update={"pack_dir": path})}
    )
    bad = await controlled_run(mutated, cases)
    policy = gate.Policy.model_validate({"checks": {"false_flag_rate": {"max": 0.02}}})
    normal = gate.check_metrics(compute_metrics(good), policy)
    broken = gate.check_metrics(compute_metrics(bad), policy)
    assert all(c.passed for c in normal)
    assert any(
        not c.passed and c.metric == "false_flag_rate" and c.reason == "threshold_exceeded"
        for c in broken
    )
    assert (
        compute_metrics(bad).overall.rates["false_flag_rate"].numerator
        > compute_metrics(good).overall.rates["false_flag_rate"].numerator
    )
    # Stub provenance must still block any release claim, including the healthy run.
    report = build_report(
        good, extraction_mode="stub", stub_components=("text_layer", "segmenter", "classifier")
    )
    assert not gate.evaluate(report, policy).passed


@pytest.mark.slow
async def test_delayed_notice_rule_version_is_caught_on_ci_subset(controlled_corpus, tmp_path):
    settings, cases = controlled_corpus
    good = await controlled_run(settings, cases)
    path = copied_pack(
        tmp_path,
        "vic.rent_increase.notice_period.v2.yaml",
        "effective_from: 2021-03-28",
        "effective_from: 2022-03-28",
    )
    mutated = settings.model_copy(
        update={"rules": settings.rules.model_copy(update={"pack_dir": path})}
    )
    bad = await controlled_run(mutated, cases)
    policy = gate.Policy.model_validate({"checks": {"rule_version_accuracy": {"min": 1.0}}})
    assert all(c.passed for c in gate.check_metrics(compute_metrics(good), policy))
    assert any(
        not c.passed and c.metric == "rule_version_accuracy"
        for c in gate.check_metrics(compute_metrics(bad), policy)
    )
    rate = compute_metrics(bad).overall.rates["rule_version_accuracy"]
    assert rate.numerator < rate.denominator
