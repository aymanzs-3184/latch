"""Exact hand-computed denominators, Wilson intervals and missing-data handling."""

from dataclasses import replace

import pytest

from corpus.schema import ManifestClause
from latch.classifier.metrics import category_report, risk_report
from latch.contracts import (
    Clause,
    ClauseCategory,
    ClauseId,
    ClauseLabel,
    Era,
    FieldName,
    Outcome,
    Risk,
)
from latch.evaluation.metrics import OUTCOMES, Rate, compute_metrics, wilson_interval
from latch.evaluation.runner import CaseResult

from .metric_cases import DOC_ID, RULE, field, result


def three_cases() -> tuple[CaseResult, CaseResult, CaseResult]:
    a = result("a", actual=Outcome.BREACH)
    assert a.extraction is not None
    raw_a = a.extraction.model_copy(
        update={
            "fields": a.extraction.fields
            | {
                FieldName.RENT_AMOUNT: field(FieldName.RENT_AMOUNT, "999.00"),
                FieldName.BOND_AMOUNT: field(FieldName.BOND_AMOUNT, "3000.00", 0.7),
            }
        }
    )
    a = replace(
        a,
        extraction=raw_a,
        assisted_extraction=raw_a.with_answers({FieldName.BOND_AMOUNT: "2080.00"}),
        gated=[FieldName.BOND_AMOUNT],
    )
    b = result("b", tier="scan", expected=Outcome.BREACH, actual_version=2)
    assert b.extraction is not None
    raw_b = b.extraction.model_copy(
        update={
            "fields": b.extraction.fields
            | {
                FieldName.AGREEMENT_DATE: field(FieldName.AGREEMENT_DATE, None),
            }
        }
    )
    b = replace(
        b,
        extraction=raw_b,
        assisted_extraction=raw_b.with_answers({FieldName.AGREEMENT_DATE: "2026-09-01"}),
        gated=[FieldName.AGREEMENT_DATE],
    )
    c = replace(
        result("c", tier="photo", expected=Outcome.BREACH),
        extraction=None,
        assisted_extraction=None,
        determination=None,
        error="cassette_missing",
        error_stage="extract",
    )
    return a, b, c


def test_hand_computed_metrics_do_not_score_assisted_values_as_model_predictions():
    m = compute_metrics(three_cases())
    rates = m.overall.rates
    expected = {
        "extraction_accuracy": (9, 18),
        "assisted_extraction_accuracy": (11, 18),
        "confident_error_rate": (1, 10),
        "false_flag_rate": (1, 1),
        "recall_injected": (0, 2),
        "rule_precision": (0, 1),
        "rule_outcome_accuracy": (0, 3),
        "rule_version_accuracy": (1, 3),
        "rule_result_coverage": (2, 3),
        "extraction_coverage": (2, 3),
        "gate_coverage": (2, 3),
        "gate_precision": (2, 2),
        "gate_recall": (2, 3),
        "abstention_rate": (2, 3),
        "pipeline_error_rate": (1, 3),
    }
    for name, (n, d) in expected.items():
        assert rates[name] == Rate(n, d), name
    assert rates["extraction_accuracy.rent_amount"] == Rate(1, 3)
    assert rates["extraction_accuracy.bond_amount"] == Rate(1, 3)
    assert m.overall.cassette_missing == 1
    assert m.overall.errors == {"cassette_missing": 1}


def test_wilson_known_values_and_no_observations():
    assert wilson_interval(5, 10) == pytest.approx((0.2365930905, 0.7634069095))
    assert wilson_interval(0, 10) == pytest.approx((0, 0.2775327999))
    assert wilson_interval(10, 10) == pytest.approx((0.7224672001, 1))
    assert wilson_interval(0, 0) is None
    assert Rate(0, 0).value is None
    assert Rate(0, 0).ci95 is None
    assert Rate(0, 5).value == 0


@pytest.mark.parametrize("n,d", [(-1, 1), (2, 1), (0, -1)])
def test_invalid_counts_are_rejected(n, d):
    with pytest.raises(ValueError):
        Rate(n, d)


def test_tier_source_era_and_cross_product_are_real_partitions():
    a, b, c = three_cases()
    b = replace(b, case=b.case.model_copy(update={"source": "organic", "era": Era.PRE_2021}))
    m = compute_metrics([a, b, c])
    assert {k: g.case_count for k, g in m.by_tier.items()} == {"clean": 1, "scan": 1, "photo": 1}
    assert m.by_source["organic"].case_count == 1
    assert m.by_era["pre_2021"].case_count == 1
    assert "scan/organic/pre_2021" in m.by_stratum
    assert sum(g.case_count for g in m.by_stratum.values()) == m.overall.case_count
    assert m.by_tier["photo"].rates["extraction_accuracy"].value == 0
    assert m.by_tier["photo"].rates["confident_error_rate"].value is None


def test_six_by_six_confusion_keeps_missing_outcomes_separate():
    m = compute_metrics(three_cases())
    rule = m.per_rule[RULE]
    matrix = rule.confusion
    assert len(matrix) == len(OUTCOMES) == 6
    assert all(len(row) == 6 for row in matrix)
    assert matrix[OUTCOMES.index("compliant")][OUTCOMES.index("breach")] == 1
    assert matrix[OUTCOMES.index("breach")][OUTCOMES.index("compliant")] == 1
    assert sum(map(sum, matrix)) == 2
    assert rule.missing_by_expected["breach"] == 1


@pytest.mark.parametrize("outcome", list(Outcome))
def test_false_flag_denominator_includes_every_nonbreach_outcome(outcome):
    m = compute_metrics([result(expected=outcome, actual=Outcome.BREACH)])
    rate = m.overall.rates["false_flag_rate"]
    assert rate == (Rate(0, 0) if outcome == Outcome.BREACH else Rate(1, 1))


def test_missing_rule_is_not_a_correct_null_version_or_not_assessed():
    a = result(expected=Outcome.NOT_ASSESSED, expected_version=None)
    assert a.determination is not None
    a = replace(a, determination=a.determination.model_copy(update={"results": ()}))
    rates = compute_metrics([a]).overall.rates
    assert rates["rule_version_accuracy"] == Rate(0, 1)
    assert rates["rule_outcome_accuracy"] == Rate(0, 1)
    assert rates["rule_result_coverage"] == Rate(0, 1)
    present = result(
        expected=Outcome.NOT_ASSESSED,
        actual=Outcome.NOT_ASSESSED,
        expected_version=None,
        actual_version=None,
    )
    assert compute_metrics([present]).overall.rates["rule_version_accuracy"] == Rate(1, 1)


def test_missing_determination_or_wrong_mode_cannot_look_successful():
    a = replace(result(), determination=None)
    m = compute_metrics([a])
    assert m.overall.errors == {"determination_missing": 1}
    assert m.overall.rates["rule_outcome_accuracy"] == Rate(0, 1)
    b = result()
    assert b.determination is not None
    b = replace(b, determination=b.determination.model_copy(update={"mode": "production"}))
    assert compute_metrics([b]).overall.errors == {"invalid_determination_mode": 1}


def test_occluded_fields_are_excluded_from_accuracy_but_must_be_gated():
    a = result()
    a = replace(a, case=a.case.model_copy(update={"occluded_fields": [FieldName.BOND_AMOUNT]}))
    m = compute_metrics([a])
    assert m.overall.rates["extraction_accuracy"] == Rate(5, 5)
    assert m.overall.rates["occlusion_handling"] == Rate(0, 1)
    assert m.overall.rates["gate_recall"] == Rate(0, 1)
    a = replace(a, gated=[FieldName.BOND_AMOUNT])
    assert compute_metrics([a]).overall.rates["occlusion_handling"] == Rate(1, 1)


def test_absent_optional_field_is_correct_but_missing_extraction_is_not():
    a = result()
    assert a.case.truth_fields[FieldName.END_DATE] is None
    assert compute_metrics([a]).overall.rates["extraction_accuracy.end_date"] == Rate(1, 1)
    a = replace(
        a, extraction=None, assisted_extraction=None, determination=None, error="cassette_missing"
    )
    assert compute_metrics([a]).overall.rates["extraction_accuracy.end_date"] == Rate(0, 1)


def test_user_fields_are_not_counted_as_confident_model_predictions():
    a = result()
    assert a.extraction is not None
    x = a.extraction.with_answers({FieldName.BOND_AMOUNT: "2080.00"})
    a = replace(a, extraction=x, assisted_extraction=x)
    assert compute_metrics([a]).overall.rates["confident_error_rate"] == Rate(0, 5)


def test_tolerance_membership_is_explicit_not_inferred_from_mutated_engine_values():
    a = result()
    assert a.determination is not None
    r = a.determination.results[0].model_copy(update={"computed": {"cap": "0", "tolerance": "0"}})
    a = replace(a, determination=a.determination.model_copy(update={"results": (r,)}))
    assert compute_metrics([a]).tolerance_band is None
    empty = compute_metrics([a], tolerance_band_case_ids=[])
    assert empty.tolerance_band is not None and empty.tolerance_band.case_count == 0
    known = compute_metrics([a], tolerance_band_case_ids=[a.case.case_id])
    assert known.tolerance_band is not None and known.tolerance_band.case_count == 1
    assert known.tolerance_band_bond is not None
    assert known.tolerance_band_bond.rates["false_flag_rate"] == Rate(0, 1)
    with pytest.raises(ValueError, match="belong"):
        compute_metrics([a], tolerance_band_case_ids=["unknown-case"])


def test_empty_and_duplicate_inputs_and_bad_thresholds():
    m = compute_metrics([])
    assert m.overall.case_count == 0
    assert all(rate.value is None for rate in m.overall.rates.values())
    assert list(m.by_tier) == ["clean", "scan", "photo"]
    assert m.per_rule == {}
    with pytest.raises(ValueError, match="duplicate"):
        compute_metrics([result(), result()])
    for threshold in [float("nan"), float("inf"), -0.1, 1.1]:
        with pytest.raises(ValueError):
            compute_metrics([], confidence_threshold=threshold)


def test_unexpected_rules_are_reported_as_unscored_not_used_as_gold():
    a = result()
    assert a.determination is not None
    extra = a.determination.results[0].model_copy(update={"rule_id": "vic.new.rule"})
    a = replace(
        a,
        determination=a.determination.model_copy(
            update={"results": (*a.determination.results, extra)}
        ),
    )
    m = compute_metrics([a])
    assert m.overall.unscored_rule_ids == ("vic.new.rule",)
    assert m.overall.rates["rule_outcome_accuracy"] == Rate(1, 1)


def test_duplicate_rule_results_are_not_silently_overwritten():
    a = result()
    assert a.determination is not None
    a = replace(
        a, determination=a.determination.model_copy(update={"results": a.determination.results * 2})
    )
    with pytest.raises(ValueError, match="duplicate actual rule"):
        compute_metrics([a])


def with_clauses(a: CaseResult) -> CaseResult:
    gold = [
        ManifestClause(
            ordinal=0,
            text="Ordinary cleaning terms",
            category=ClauseCategory.OTHER,
            risk=Risk.OK,
            bank_id=None,
        ),
        ManifestClause(
            ordinal=1,
            text="The bond will not be returned",
            category=ClauseCategory.BOND,
            risk=Risk.REVIEW,
            bank_id=None,
        ),
    ]
    clauses = tuple(
        Clause(
            clause_id=ClauseId(f"c{i + 10:04d}"), document_id=DOC_ID, ordinal=i + 10, text=g.text
        )
        for i, g in enumerate(gold)
    )
    labels = [
        ClauseLabel(
            clause_id=c.clause_id,
            category=ClauseCategory.OTHER if i == 0 else ClauseCategory.REPAIRS,
            risk=Risk.REVIEW if i == 0 else Risk.OK,
            category_scores={k: float(k == ClauseCategory.OTHER) for k in ClauseCategory},
            risk_score=0.9 if i == 0 else 0.1,
            model_id="test",
        )
        for i, c in enumerate(clauses)
    ]
    return replace(
        a, case=a.case.model_copy(update={"clauses": gold}), clauses=clauses, labels=labels
    )


def test_classifier_uses_shared_metrics_and_text_alignment_not_ordinals():
    a = with_clauses(result())
    m = compute_metrics([a])
    rates = m.overall.rates
    assert rates["classifier_alignment"] == Rate(2, 2)
    assert rates["classifier_category_accuracy"] == Rate(1, 2)
    assert rates["classifier_review_false_flag"] == Rate(1, 1)
    assert rates["classifier_review_precision"] == Rate(0, 1)
    assert rates["classifier_review_recall"] == Rate(0, 1)
    assert m.overall.classifier.category == category_report(
        [ClauseCategory.OTHER, ClauseCategory.BOND], [p.category for p in a.labels]
    )
    shared_risk = risk_report([Risk.OK, Risk.REVIEW], [0.9, 0.1], 0.5)
    assert m.overall.classifier.risk_auprc == shared_risk["auprc"]


def test_unmatched_and_ambiguous_clauses_do_not_get_fabricated_labels():
    a = with_clauses(result())
    # Same ordinal as gold, wrong text: must not be paired.
    clauses = (a.clauses[0].model_copy(update={"ordinal": 0, "text": "different text"}),)
    a = replace(a, clauses=clauses)
    m = compute_metrics([a])
    assert m.overall.rates["classifier_alignment"] == Rate(0, 2)
    assert m.overall.rates["classifier_category_accuracy"] == Rate(0, 2)
    assert m.overall.classifier.category is None
    a = with_clauses(result())
    a = replace(a, clauses=(*a.clauses, a.clauses[0]))
    assert compute_metrics([a]).overall.rates["classifier_alignment"] == Rate(1, 2)


def test_organic_clauses_do_not_enter_synthetic_review_false_flags():
    a = with_clauses(result(source="organic"))
    assert compute_metrics([a]).overall.rates["classifier_review_false_flag"] == Rate(0, 0)


def test_classifier_operating_point_uses_labels_instead_of_assuming_a_model_threshold():
    a = with_clauses(result())
    a = replace(a, labels=[p.model_copy(update={"risk_score": 0.01}) for p in a.labels])
    rates = compute_metrics([a]).overall.rates
    assert rates["classifier_review_false_flag"] == Rate(1, 1)
    assert rates["classifier_review_precision"] == Rate(0, 1)


def test_latency_is_milliseconds_and_invalid_durations_are_not_serialized():
    a = replace(result("a"), timings_ms={"render": 10, "extract": 20})
    b = replace(result("b"), timings_ms={"render": 30, "extract": float("nan"), "rules": -1})
    latency = compute_metrics([a, b]).overall.latency
    assert latency["render"].count == 2
    assert latency["render"].mean_ms == latency["render"].p50_ms == 20
    assert latency["render"].p95_ms == 29
    assert latency["extract"].count == 1
    assert latency["total"].mean_ms == 30
