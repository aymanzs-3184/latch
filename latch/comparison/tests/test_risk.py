from datetime import date
from uuid import UUID, uuid4

import numpy as np
import pytest

from latch.comparison.risk import CheckedLease, clause_similarities, compare_risk
from latch.comparison.semantic import ModelUnavailable
from latch.contracts import (
    Clause,
    ClauseId,
    Determination,
    Flag,
    Outcome,
    Report,
    ReportItem,
    RuleId,
    RuleResult,
    Severity,
    TemporalAnchor,
    Timeline,
    Verdict,
)

BOND = "vic.bond.maximum"


def result(rule_id: str, outcome: Outcome, *, enabled: bool = True) -> RuleResult:
    return RuleResult(
        rule_id=RuleId(rule_id),
        rule_version=3,
        enabled=enabled,
        anchor=TemporalAnchor.AGREEMENT_DATE,
        anchor_date=date(2026, 1, 1),
        outcome=outcome,
        reason_code="x",
        severity=Severity.HIGH,
        inputs={},
        computed={},
        citation=None,
        message_key=f"rule.{rule_id}.{outcome.value}",
        params={},
    )


def rule_flag(rule_id: str, severity: Severity = Severity.HIGH) -> Flag:
    return Flag(
        flag_id=f"rule:{rule_id}@3",
        origin="rule",
        outcome=Outcome.BREACH,
        severity=severity,
        rule_id=RuleId(rule_id),
        message_key=f"rule.{rule_id}.breach",
    )


def clause_flag(clause_id: str, severity: Severity = Severity.MEDIUM) -> Flag:
    return Flag(
        flag_id=f"clause:{clause_id}",
        origin="classifier",
        outcome=Outcome.REVIEW,
        severity=severity,
        clause_id=ClauseId(clause_id),
        message_key="clause.fees.review",
    )


def lease(
    texts: list[str],
    *,
    results: tuple[RuleResult, ...] = (),
    flags: tuple[Flag, ...] = (),
) -> CheckedLease:
    doc = uuid4()
    clauses = [
        Clause(clause_id=ClauseId(f"c{i:04d}"), document_id=doc, ordinal=i, text=t)
        for i, t in enumerate(texts)
    ]
    det = Determination(
        document_id=doc,
        timeline=Timeline(agreement_date=date(2026, 1, 1), assessment_date=date(2026, 10, 1)),
        mode="evaluation",
        results=results,
        flags=flags,
        rule_pack_sha="0" * 64,
        engine_version="test",
    )
    items = tuple(
        ReportItem(
            flag_id=f.flag_id,
            outcome=f.outcome,
            severity=f.severity,
            title=f.flag_id,
            body="b",
            next_action="n",
        )
        for f in flags
    )
    report = Report(
        document_id=doc,
        locale="en",
        verdict=Verdict.ISSUES_FOUND if items else Verdict.NO_ISSUES_IN_SCOPE,
        headline="h",
        summary="s",
        items=items,
        checked=(),
        not_checked=("general",),
        referrals=(),
        disclaimer="d",
        rule_pack_sha="0" * 64,
        engine_version="test",
    )
    return CheckedLease(report=report, determination=det, clauses=clauses)


def compare(old: CheckedLease, new: CheckedLease):
    shape = (len(old.clauses), len(new.clauses))
    return compare_risk(old, new, np.zeros(shape, dtype=np.float32))


TERMS = [
    "The renter must keep the premises reasonably clean.",
    "The renter must pay a cleaning fee of $300 at the end of the tenancy.",
    "Smoking is not permitted inside the premises.",
]


def kinds(comparison) -> list[tuple[str, str]]:
    return [(c.kind, c.reason) for c in comparison.changes]


def test_rule_breach_assessed_clear_in_the_update_is_risk_removed():
    old = lease(TERMS, results=(result(BOND, Outcome.BREACH),), flags=(rule_flag(BOND),))
    new = lease(TERMS, results=(result(BOND, Outcome.COMPLIANT),))
    c = compare(old, new)
    assert kinds(c) == [("removed", "rule_assessed")]
    assert (c.direction, c.removed.high, c.added.high) == ("improved", 1, 0)
    assert c.changes[0].old is not None and c.changes[0].new is None


@pytest.mark.parametrize(
    "outcome, enabled",
    [(Outcome.INSUFFICIENT_DATA, True), (Outcome.NOT_ASSESSED, False), (Outcome.COMPLIANT, False)],
)
def test_rule_that_could_not_assess_the_update_is_unclear_never_credited(outcome, enabled):
    old = lease(TERMS, results=(result(BOND, Outcome.BREACH),), flags=(rule_flag(BOND),))
    new = lease(TERMS, results=(result(BOND, outcome, enabled=enabled),))
    c = compare(old, new)
    assert kinds(c) == [("unclear", "rule_not_assessed")]
    assert c.direction == "unchanged" and c.removed.high == 0


def test_new_rule_breach_after_a_clear_old_check_is_risk_added():
    old = lease(TERMS, results=(result(BOND, Outcome.COMPLIANT),))
    new = lease(TERMS, results=(result(BOND, Outcome.BREACH),), flags=(rule_flag(BOND),))
    c = compare(old, new)
    assert kinds(c) == [("added", "rule_assessed")]
    assert (c.direction, c.added.high) == ("worsened", 1)


def test_rule_breach_in_both_versions_remains():
    both = (result(BOND, Outcome.BREACH),)
    c = compare(
        lease(TERMS, results=both, flags=(rule_flag(BOND),)),
        lease(TERMS, results=both, flags=(rule_flag(BOND),)),
    )
    assert kinds(c) == [("remaining", "rule_assessed")]
    assert c.direction == "unchanged"


def test_removed_flagged_clause_is_risk_removed():
    old = lease(TERMS, flags=(clause_flag("c0001"),))
    new = lease([TERMS[0], TERMS[2]])
    c = compare(old, new)
    assert kinds(c) == [("removed", "clause_removed")]
    assert (c.direction, c.removed.medium) == ("improved", 1)


def test_reworded_clause_no_longer_flagged_is_risk_removed():
    old = lease(TERMS, flags=(clause_flag("c0001"),))
    reworded = [
        TERMS[0],
        TERMS[1].replace(
            "must pay a cleaning fee of $300",
            "may pay a cleaning fee of $300 if the premises are not clean",
        ),
        TERMS[2],
    ]
    c = compare(old, lease(reworded))
    assert kinds(c) == [("removed", "clause_reworded")]


def test_same_wording_flagged_in_one_check_only_is_never_credited():
    c = compare(lease(TERMS), lease(TERMS, flags=(clause_flag("c0001"),)))
    assert kinds(c) == [("remaining", "same_wording")]
    assert c.direction == "unchanged"
    c = compare(lease(TERMS, flags=(clause_flag("c0001"),)), lease(TERMS))
    assert kinds(c) == [("remaining", "same_wording")]


def test_added_flagged_clause_with_a_removal_is_mixed():
    old = lease(TERMS, flags=(clause_flag("c0002", Severity.LOW),))
    added = "The rental provider may enter the premises at any time without notice."
    new = lease([TERMS[0], TERMS[1], added], flags=(clause_flag("c0002", Severity.HIGH),))
    c = compare(old, new)
    assert sorted(kinds(c)) == [("added", "clause_added"), ("removed", "clause_removed")]
    assert c.changes[0].kind == "removed", "removed items are listed first"
    assert (c.direction, c.removed.low, c.added.high) == ("mixed", 1, 1)


def test_lower_severity_for_the_same_reworded_clause_is_reduced():
    old = lease(TERMS, flags=(clause_flag("c0001", Severity.HIGH),))
    new_terms = [TERMS[0], TERMS[1].replace("$300", "$150"), TERMS[2]]
    c = compare(old, lease(new_terms, flags=(clause_flag("c0001", Severity.LOW),)))
    assert kinds(c) == [("reduced", "clause_reworded")]
    assert c.direction == "improved" and c.removed.high == 0, "reduced is not counted as removed"


def test_reports_are_carried_through_unchanged():
    old, new = lease(TERMS), lease(TERMS)
    c = compare(old, new)
    assert (c.old_report, c.new_report) == (old.report, new.report)
    assert (c.changes, c.direction) == ((), "unchanged")
    assert UUID(str(c.new_report.document_id))


def test_similarities_fall_back_to_lexical_when_the_model_is_missing():
    def missing(texts):
        raise ModelUnavailable

    assert clause_similarities(missing, ["a"], ["b", "c"]).shape == (1, 2)
    assert not clause_similarities(missing, ["a"], ["b"]).any()
    assert clause_similarities(missing, [], ["b"]).shape == (0, 1)

    def unit(texts):
        return np.ones((len(texts), 2), dtype=np.float32) / np.float32(np.sqrt(2))

    assert clause_similarities(unit, ["a"], ["b"])[0, 0] == pytest.approx(1.0)
