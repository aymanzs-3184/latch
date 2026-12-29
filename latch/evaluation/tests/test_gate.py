"""Hand-built reports verify policy arithmetic; these are not real model observations."""

import json
from dataclasses import replace

import pytest
from pydantic import ValidationError

from latch.contracts import Outcome
from latch.evaluation import gate
from latch.evaluation.metrics import Rate
from latch.evaluation.report import EvaluationReport, RunMetadata, build_report

from .metric_cases import ROOT, result


def replay_report() -> EvaluationReport:
    rows = [
        result(f"{tier}-{i}", tier=tier, expected=outcome, actual=outcome)
        for tier in ("clean", "scan", "photo")
        for i, outcome in enumerate((Outcome.COMPLIANT, Outcome.BREACH))
    ]
    run = RunMetadata(
        manifest_sha256="a" * 64, subset="ci", mode_reason="configured_replay",
        extractor_model_id="unit-test-vlm", prompt_version="extract_v1", samples=3,
        temperature=0.2, classifier_mode="keywords", assessment_date="2026-09-30",
        redact_addresses=False, rule_pack_shas=("test-pack",), engine_versions=("test-engine",),
    )  # fmt: skip
    return build_report(rows, extraction_mode="replay", run=run)


def unit_policy(**checks: object) -> gate.Policy:
    """An in-memory unit-test policy, never an approved repository safety policy."""
    return gate.Policy.model_validate({"status": "approved", "subset": "ci", "checks": checks})


def with_rate(report: EvaluationReport, scope: str, name: str, n: int, d: int) -> EvaluationReport:
    group = report.metrics.overall if scope == "overall" else report.metrics.by_tier[scope]
    changed = replace(group, rates=group.rates | {name: Rate(n, d)})
    metrics = (
        replace(report.metrics, overall=changed)
        if scope == "overall"
        else replace(report.metrics, by_tier=report.metrics.by_tier | {scope: changed})
    )
    return replace(report, metrics=metrics)


def test_complete_hand_built_report_and_matching_baseline_pass_all_draft_numeric_checks():
    draft = gate.load_policy(ROOT / "latch/evaluation/thresholds.proposed.yaml")
    report = replay_report()
    baseline = gate.baseline_candidate(report, "1" * 40)
    assert all(c.passed for c in gate.check_metrics(report.metrics, draft, baseline.rates))
    pending = gate.evaluate(report, draft, baseline)
    assert not pending.passed
    assert [c.reason for c in pending.checks if not c.passed] == ["policy_review_pending"]
    # This copy is a unit-test fixture only. It does not approve the on-disk draft.
    approved_fixture = draft.model_copy(update={"status": "approved"})
    assert gate.evaluate(report, approved_fixture, baseline).passed


@pytest.mark.parametrize(
    ("metric", "n", "d", "bound", "passes"),
    [
        ("false_flag_rate", 2, 100, {"max": 0.02}, True),
        ("false_flag_rate", 3, 100, {"max": 0.02}, False),
        ("recall_injected", 90, 100, {"min": 0.90}, True),
        ("recall_injected", 89, 100, {"min": 0.90}, False),
        ("confident_error_rate", 1, 100, {"max": 0.01}, True),
        ("abstention_rate", 20, 100, {"max": 0.20}, True),
        ("rule_version_accuracy", 99, 100, {"min": 1.0}, False),
        ("false_flag_rate", 0, 0, {"max": 0.02}, False),
    ],
)
def test_point_estimate_bounds_are_inclusive_and_zero_observations_fail(
    metric, n, d, bound, passes
):
    report = with_rate(replay_report(), "overall", metric, n, d)
    checks = gate.check_metrics(report.metrics, unit_policy(**{metric: bound}))
    assert len(checks) == 1
    assert checks[0].passed == passes
    if not d:
        assert checks[0].reason == "no_observations"


@pytest.mark.parametrize(("current", "passes"), [(24, True), (25, True), (26, False), (10, True)])
def test_regression_is_percentage_points_and_exact_equality_does_not_flap(current, passes):
    report = with_rate(replay_report(), "overall", "false_flag_rate", current, 1000)
    policy = unit_policy(false_flag_rate={"max": 1.0, "max_regression_pp": 0.5})
    base = {"overall/false_flag_rate": gate.RateCounts(numerator=20, denominator=1000)}
    checks = gate.check_metrics(report.metrics, policy, base)
    regression = checks[1]
    assert regression.criterion == "max_regression_pp"
    assert regression.passed == passes
    assert regression.actual == pytest.approx((current - 20) / 10)


def test_bad_photo_rate_cannot_hide_in_pooled_rate_and_empty_required_tiers_fail():
    report = with_rate(replay_report(), "photo", "false_flag_rate", 1, 2)
    checks = gate.check_metrics(
        report.metrics, unit_policy(false_flag_rate={"max": 0.02, "scope": "all_tiers"})
    )
    assert [c.scope for c in checks if not c.passed] == ["photo"]
    report = with_rate(report, "scan", "false_flag_rate", 0, 0)
    checks = gate.check_metrics(
        report.metrics, unit_policy(false_flag_rate={"max": 1.0, "scope": ["scan"]})
    )
    assert checks[0].reason == "no_observations"


def test_field_selection_uses_each_named_field_in_each_required_tier():
    report = with_rate(replay_report(), "scan", "extraction_accuracy.bond_amount", 0, 2)
    policy = unit_policy(
        extraction_accuracy={
            "min": 0.95,
            "fields": ["rent_amount", "bond_amount"],
            "scope": ["clean", "scan"],
        }
    )
    checks = gate.check_metrics(report.metrics, policy)
    assert len(checks) == 4
    assert [(c.scope, c.metric) for c in checks if not c.passed] == [
        ("scan", "extraction_accuracy.bond_amount")
    ]


@pytest.mark.parametrize(
    "kind", ["stub", "live", "record", "no_metadata", "empty", "error", "coverage", "wrong_subset"]
)
def test_release_prerequisites_fail_closed_even_with_loose_numeric_limits(kind):
    report = replay_report()
    assert report.run is not None
    if kind == "stub":
        report = replace(report, stub_components=("extractor",))
    elif kind in {"live", "record"}:
        report = replace(report, extraction_mode=kind)
    elif kind == "no_metadata":
        report = replace(report, run=None)
    elif kind == "empty":
        report = replace(report, cases=())
    elif kind == "error":
        report = replace(
            report,
            metrics=replace(
                report.metrics,
                overall=replace(report.metrics.overall, errors={"cassette_missing": 1}),
            ),
        )
    elif kind == "coverage":
        report = with_rate(report, "overall", "rule_result_coverage", 1, 2)
    else:
        assert report.run is not None
        report = replace(report, run=replace(report.run, subset="all"))
    assert not gate.evaluate(report, unit_policy(false_flag_rate={"max": 1.0})).passed
    if kind != "wrong_subset":
        with pytest.raises(gate.GateConfigError, match="complete_replay"):
            gate.baseline_candidate(report, "1" * 40)


@pytest.mark.parametrize(
    "field,value",
    [
        ("manifest_sha256", "b" * 64),
        ("extractor_model_id", "different-model"),
        ("prompt_version", "extract_v2"),
        ("samples", 4),
        ("temperature", 0.3),
        ("assessment_date", "2026-10-01"),
        ("redact_addresses", True),
        ("subset", "all"),
    ],
)
def test_baseline_comparison_refuses_changed_evaluation_context(field, value):
    report = replay_report()
    baseline = gate.baseline_candidate(report, "1" * 40)
    assert report.run is not None
    report = replace(report, run=replace(report.run, **{field: value}))
    decision = gate.evaluate(
        report, unit_policy(false_flag_rate={"max": 0.02, "max_regression_pp": 0.5}), baseline
    )
    assert not decision.passed
    assert any(c.reason == "baseline_context_mismatch" for c in decision.checks)


def test_missing_baseline_and_missing_baseline_observations_fail_regression():
    report = replay_report()
    policy = unit_policy(false_flag_rate={"max": 0.02, "max_regression_pp": 0.5})
    decision = gate.evaluate(report, policy)
    assert not decision.passed and any(c.reason == "baseline_missing" for c in decision.checks)
    baseline = gate.baseline_candidate(report, "1" * 40).model_copy(update={"rates": {}})
    decision = gate.evaluate(report, policy, baseline)
    assert not decision.passed
    assert any(c.reason == "baseline_or_observations_missing" for c in decision.checks)


def test_pack_changes_can_be_compared_but_case_selection_and_confidence_changes_cannot():
    report = replay_report()
    baseline = gate.baseline_candidate(report, "1" * 40)
    policy = unit_policy(false_flag_rate={"max": 0.02, "max_regression_pp": 0.5})
    assert report.run is not None
    changed_pack = replace(
        report,
        run=replace(report.run, rule_pack_shas=("new-pack",), engine_versions=("new-engine",)),
    )
    assert gate.evaluate(changed_pack, policy, baseline).passed
    for changed in (
        replace(report, cases=report.cases[:-1]),
        replace(report, metrics=replace(report.metrics, confidence_threshold=0.9)),
    ):
        assert not gate.evaluate(changed, policy, baseline).passed


@pytest.mark.parametrize(
    "checks",
    [
        {},
        {"typo_metric": {"max": 1.0}},
        {"false_flag_rate": {}},
        {"false_flag_rate": {"min": 0.5, "max": 0.1}},
        {"false_flag_rate": {"max": float("nan")}},
        {"false_flag_rate": {"max": True}},
        {"false_flag_rate": {"max": 2.0}},
        {"false_flag_rate": {"max": 0.02, "scope": []}},
        {"false_flag_rate": {"max": 0.02, "scope": ["scan", "scan"]}},
        {"recall_injected": {"min": 0.9, "max_regression_pp": 0.5}},
        {"false_flag_rate": {"max": 0.02, "fields": ["bond_amount"]}},
        {"cassette_missing": {"max": 0.5}},
    ],
)
def test_invalid_policy_is_rejected(checks):
    with pytest.raises(ValidationError):
        gate.Policy.model_validate({"checks": checks})


def test_policy_loader_rejects_duplicates_and_does_not_echo_yaml(tmp_path):
    path = tmp_path / "policy.yaml"
    path.write_text(
        "checks:\n  false_flag_rate: {max: 0.02}\n  false_flag_rate: {max: 1.0}\n", encoding="utf-8"
    )
    with pytest.raises(gate.GateConfigError, match="mapping_key"):
        gate.load_policy(path)
    path.write_text("checks: {PRIVATE_SENTINEL: {max: 1}}", encoding="utf-8")
    with pytest.raises(gate.GateConfigError, match=r"^policy_unreadable_or_invalid$"):
        gate.load_policy(path)


def test_recursive_policy_aliases_fail_with_a_safe_configuration_error(tmp_path):
    path = tmp_path / "recursive-policy.yaml"
    path.write_text("checks: &self {false_flag_rate: *self}\n", encoding="utf-8")
    with pytest.raises(gate.GateConfigError, match=r"^policy_unreadable_or_invalid$"):
        gate.load_policy(path)


def test_baseline_serialization_counts_and_gate_outputs_are_safe_and_utf8(tmp_path):
    report = replay_report()
    baseline = gate.baseline_candidate(report, "1" * 40)
    path = tmp_path / "baseline.candidate.json"
    path.write_text(baseline.model_dump_json(), encoding="utf-8")
    assert gate.load_baseline(path) == baseline
    payload = json.loads(path.read_text("utf-8"))
    assert payload["rates"]["overall/false_flag_rate"] == {"numerator": 0, "denominator": 3}
    decision = gate.evaluate(report, unit_policy(false_flag_rate={"max": 0.02}), baseline)
    json_path, markdown_path = gate.write_result(decision, tmp_path)
    assert json.loads(json_path.read_text("utf-8"))["passed"] is True
    assert "percentage points (pp)" in markdown_path.read_text("utf-8")
    for text in (path.read_text("utf-8"), markdown_path.read_text("utf-8")):
        assert "520.00" not in text and "2080.00" not in text
    with pytest.raises(ValidationError):
        gate.RateCounts(numerator=2, denominator=1)
    path.write_text('{"PRIVATE_SENTINEL": 1}', encoding="utf-8")
    with pytest.raises(gate.GateConfigError, match=r"^baseline_unreadable_or_invalid$"):
        gate.load_baseline(path)
