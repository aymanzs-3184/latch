"""Small hand-labelled results for exact metric/report tests, not model measurements."""

from datetime import date
from pathlib import Path
from uuid import UUID

from corpus.schema import ExpectedRule, ManifestCase
from latch.contracts import (
    Determination,
    ExtractedField,
    FieldName,
    LeaseExtraction,
    Outcome,
    RuleId,
    RuleResult,
    Severity,
    TemporalAnchor,
    Timeline,
)
from latch.evaluation.runner import ASSESSMENT_DATE, CaseResult

RULE = RuleId("vic.bond.maximum")
ROOT = Path(__file__).resolve().parents[3]
BASE = ManifestCase.model_validate_json(
    (ROOT / "corpus/tests/fixtures/manifest_small.jsonl").read_text("utf-8").splitlines()[0]
)
DOC_ID = UUID("00000000-0000-4000-8000-000000000001")


def field(name: FieldName, value: str | None, confidence: float = 0.99) -> ExtractedField:
    return ExtractedField(name=name, value=value, confidence=confidence, source="model")


def result(
    case_id: str = "case-a",
    *,
    tier: str = "clean",
    source: str = "synthetic",
    expected: Outcome = Outcome.COMPLIANT,
    actual: Outcome = Outcome.COMPLIANT,
    expected_version: int | None = 1,
    actual_version: int | None = 1,
) -> CaseResult:
    case = BASE.model_copy(
        update={
            "case_id": case_id,
            "tier": tier,
            "source": source,
            "expected_rules": {RULE: ExpectedRule(outcome=expected, rule_version=expected_version)},
        }
    )
    extraction = LeaseExtraction(
        document_id=DOC_ID,
        model_id="test-model",
        prompt_version="extract_v1",
        fields={n: field(n, value) for n, value in case.truth_fields.items()},
    )
    agreement = case.truth_fields[FieldName.AGREEMENT_DATE]
    assert agreement is not None
    timeline = Timeline(
        agreement_date=date.fromisoformat(agreement),
        assessment_date=ASSESSMENT_DATE,
    )
    rule = RuleResult(
        rule_id=RULE,
        rule_version=actual_version,
        enabled=True,
        anchor=TemporalAnchor.AGREEMENT_DATE,
        anchor_date=timeline.agreement_date,
        outcome=actual,
        reason_code="test",
        severity=Severity.HIGH,
        inputs={},
        computed={},
        citation=None,
        message_key="rule.test",
        params={},
    )
    determination = Determination(
        document_id=DOC_ID,
        timeline=timeline,
        mode="evaluation",
        results=(rule,),
        flags=(),
        rule_pack_sha="test-pack",
        engine_version="test-version",
    )
    return CaseResult(
        case=case,
        extraction=extraction,
        assisted_extraction=extraction,
        determination=determination,
        labels=[],
        gated=[],
        error=None,
        timings_ms={"render": 2.0, "extract": 3.0},
    )
