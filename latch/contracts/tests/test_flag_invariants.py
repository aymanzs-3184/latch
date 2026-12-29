from datetime import date
from uuid import uuid4

import pytest
from pydantic import ValidationError

from latch.contracts import (
    Citation,
    Determination,
    Flag,
    Outcome,
    RuleId,
    RuleResult,
    Severity,
    TemporalAnchor,
    Timeline,
)

TL = Timeline(agreement_date=date(2024, 3, 1), assessment_date=date(2024, 3, 20))


def _result(enabled: bool) -> RuleResult:
    return RuleResult(
        rule_id=RuleId("vic.bond.maximum"),
        rule_version=1,
        enabled=enabled,
        anchor=TemporalAnchor.AGREEMENT_DATE,
        anchor_date=TL.agreement_date,
        outcome=Outcome.BREACH,
        reason_code="cap_exceeded",
        severity=Severity.HIGH,
        inputs={},
        computed={},
        citation=None,
        message_key="rule.vic.bond.maximum.breach",
        params={},
    )


def _rule_flag() -> Flag:
    return Flag(
        flag_id="rule:vic.bond.maximum@1",
        origin="rule",
        outcome=Outcome.BREACH,
        severity=Severity.HIGH,
        rule_id=RuleId("vic.bond.maximum"),
        message_key="rule.vic.bond.maximum.breach",
    )


def test_classifier_breach_raises():
    with pytest.raises(ValidationError, match="only rules produce BREACH"):
        Flag(
            flag_id="clause:c0001",
            origin="classifier",
            outcome=Outcome.BREACH,
            severity=Severity.HIGH,
            clause_id="c0001",
            message_key="clause.fees.review",
        )


def test_classifier_review_ok():
    f = Flag(
        flag_id="clause:c0001",
        origin="classifier",
        outcome=Outcome.REVIEW,
        severity=Severity.MEDIUM,
        clause_id="c0001",
        message_key="clause.fees.review",
    )
    assert f.outcome is Outcome.REVIEW


def test_rule_flag_without_rule_id_raises():
    with pytest.raises(ValidationError, match="rule flags need rule_id"):
        Flag(
            flag_id="rule:x@1",
            origin="rule",
            outcome=Outcome.BREACH,
            severity=Severity.HIGH,
            message_key="rule.x.breach",
        )


def test_classifier_flag_without_clause_id_raises():
    with pytest.raises(ValidationError, match="classifier flags need clause_id"):
        Flag(
            flag_id="clause:?",
            origin="classifier",
            outcome=Outcome.REVIEW,
            severity=Severity.LOW,
            message_key="clause.x.review",
        )


@pytest.mark.parametrize("outcome", [Outcome.COMPLIANT, Outcome.NOT_ASSESSED])
def test_flags_are_breach_or_review_only(outcome: Outcome):
    with pytest.raises(ValidationError, match="BREACH or REVIEW only"):
        Flag(
            flag_id="rule:x@1",
            origin="rule",
            outcome=outcome,
            severity=Severity.LOW,
            rule_id=RuleId("x"),
            message_key="k",
        )


def test_production_flag_from_disabled_rule_raises():
    with pytest.raises(ValidationError, match="disabled rule"):
        Determination(
            document_id=uuid4(),
            timeline=TL,
            mode="production",
            results=(_result(enabled=False),),
            flags=(_rule_flag(),),
            rule_pack_sha="x",
            engine_version="0",
        )


def test_evaluation_mode_may_surface_disabled_rules():
    d = Determination(
        document_id=uuid4(),
        timeline=TL,
        mode="evaluation",
        results=(_result(enabled=False),),
        flags=(_rule_flag(),),
        rule_pack_sha="x",
        engine_version="0",
    )
    assert len(d.flags) == 1


def test_production_enabled_rule_ok():
    d = Determination(
        document_id=uuid4(),
        timeline=TL,
        mode="production",
        results=(_result(enabled=True),),
        flags=(_rule_flag(),),
        rule_pack_sha="x",
        engine_version="0",
    )
    assert d.contract_version


def test_non_pending_citation_needs_section_and_version():
    with pytest.raises(ValidationError):
        Citation(section_id=None, act_version=111, verification="certified")
    assert Citation(section_id=None, act_version=None, verification="pending").pending_review


def test_timeline_order():
    with pytest.raises(ValidationError):
        Timeline(agreement_date=date(2024, 4, 1), assessment_date=date(2024, 3, 1))
    assert TL.date_for(TemporalAnchor.NOTICE_DATE) is None
    assert TL.date_for(TemporalAnchor.AGREEMENT_DATE) == date(2024, 3, 1)
