"""Fail-closed quality checks over report point estimates and a reviewed baseline.

Thresholds are proportions; regression limits are percentage points (pp), not
relative percentages. Wilson intervals are displayed by report.py, never gated.
This module cannot approve a policy, invent a baseline or change either on disk.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from latch.contracts import FieldName

from .metrics import GROUP_RATES, TIERS, EvaluationMetrics, MetricGroup
from .report import EvaluationReport, to_json

Tier = Literal["clean", "scan", "photo"]
Number = Annotated[float, Field(strict=True, ge=0)]
Count = Annotated[int, Field(strict=True, ge=0)]
SHA256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
IDENTIFIER = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"
PERCENT_SCALE = 100


class GateConfigError(Exception):
    """Safe configuration error code; no original YAML, JSON or exception contents."""


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class Threshold(_Frozen):
    minimum: Number | None = Field(default=None, alias="min")
    maximum: Number | None = Field(default=None, alias="max")
    max_regression_pp: Number | None = None
    scope: Literal["overall", "all_tiers"] | tuple[Tier, ...] = "overall"
    fields: tuple[FieldName, ...] = ()

    @model_validator(mode="after")
    def bounds(self) -> Threshold:
        if self.minimum is None and self.maximum is None:
            raise ValueError("a min or max bound is required")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("min exceeds max")
        if isinstance(self.scope, tuple) and (
            not self.scope or len(set(self.scope)) != len(self.scope)
        ):
            raise ValueError("tier scopes must be nonempty and unique")
        if len(set(self.fields)) != len(self.fields):
            raise ValueError("fields must be unique")
        return self


class Policy(_Frozen):
    version: Annotated[int, Field(strict=True, ge=1, le=1)] = 1
    status: Literal["draft", "approved"] = "draft"
    subset: Literal["all", "ci"] = "ci"
    checks: dict[str, Threshold]
    report_only: tuple[str, ...] = ()

    @model_validator(mode="after")
    def supported(self) -> Policy:
        if not self.checks:
            raise ValueError("empty checks cannot be a quality policy")
        for metric, check in self.checks.items():
            if metric not in GROUP_RATES and metric != "cassette_missing":
                raise ValueError("unsupported gate metric")
            if check.fields and metric != "extraction_accuracy":
                raise ValueError("field selection is supported for extraction_accuracy only")
            if metric != "cassette_missing":
                if any(v is not None and v > 1 for v in (check.minimum, check.maximum)):
                    raise ValueError("rate bounds must be proportions")
            elif (
                check.fields
                or check.max_regression_pp is not None
                or any(v is not None and not v.is_integer() for v in (check.minimum, check.maximum))
            ):
                raise ValueError("cassette_missing is a count, not a regressed field rate")
            # The initial policy specifies a regression budget only for false flags.
            if check.max_regression_pp is not None and (
                metric != "false_flag_rate" or check.max_regression_pp > PERCENT_SCALE
            ):
                raise ValueError("regression pp is supported for false_flag_rate only")
        return self


class RateCounts(_Frozen):
    numerator: Count
    denominator: Count

    @model_validator(mode="after")
    def valid_counts(self) -> RateCounts:
        if self.numerator > self.denominator:
            raise ValueError("numerator exceeds denominator")
        return self


class ComparisonContext(_Frozen):
    manifest_sha256: SHA256
    subset: Literal["all", "ci"]
    case_ids: tuple[str, ...]
    extractor_model_id: Annotated[str, Field(pattern=IDENTIFIER)]
    prompt_version: Annotated[str, Field(pattern=IDENTIFIER)]
    samples: Annotated[int, Field(strict=True, ge=1)]
    temperature: float
    confidence_threshold: Annotated[float, Field(ge=0, le=1)]
    classifier_mode: Literal["keywords", "stub"]
    assessment_date: str
    redact_addresses: bool


class Baseline(_Frozen):
    version: Annotated[int, Field(strict=True, ge=1, le=1)] = 1
    source_commit: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    report_sha256: SHA256
    context: ComparisonContext
    rates: dict[str, RateCounts]
    rule_pack_shas: tuple[str, ...]
    engine_versions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CheckResult:
    scope: str
    metric: str
    criterion: str
    passed: bool
    reason: str
    actual: float | None = None
    limit: float | None = None
    baseline: float | None = None


@dataclass(frozen=True, slots=True)
class GateResult:
    passed: bool
    policy_status: str
    checks: tuple[CheckResult, ...]


def _unique_keys(node: Node) -> None:
    if isinstance(node, MappingNode):
        seen: set[tuple[str, str]] = set()
        for key, value in node.value:
            if not isinstance(key, ScalarNode) or (key.tag, key.value) in seen:
                raise GateConfigError("duplicate_or_invalid_mapping_key")
            seen.add((key.tag, key.value))
            _unique_keys(value)
    elif isinstance(node, SequenceNode):
        for child in node.value:
            _unique_keys(child)


def load_policy(path: Path) -> Policy:
    """Read a strict UTF-8 policy. Duplicate/unknown keys and invalid bounds fail."""
    try:
        text = path.read_text(encoding="utf-8")
        node = yaml.compose(text, Loader=yaml.SafeLoader)
        if node is None:
            raise GateConfigError("policy_empty")
        _unique_keys(node)
        return Policy.model_validate(yaml.safe_load(text))
    except (OSError, UnicodeError, yaml.YAMLError, ValidationError, RecursionError) as exc:
        raise GateConfigError("policy_unreadable_or_invalid") from exc


def load_baseline(path: Path) -> Baseline:
    """Read reviewed baseline counts/context; no implicit baseline regeneration."""
    try:
        return Baseline.model_validate_json(path.read_bytes())
    except (OSError, ValidationError) as exc:
        raise GateConfigError("baseline_unreadable_or_invalid") from exc


def _groups(metrics: EvaluationMetrics) -> dict[str, MetricGroup]:
    return {"overall": metrics.overall, **metrics.by_tier}


def _scopes(check: Threshold) -> tuple[str, ...]:
    if check.scope == "overall":
        return ("overall",)
    if check.scope == "all_tiers":
        return ("overall", *TIERS)
    return check.scope


def _prerequisite(metric: str, passed: bool, reason: str) -> CheckResult:
    return CheckResult("run", metric, "prerequisite", passed, "ok" if passed else reason)


def _readiness(report: EvaluationReport) -> tuple[CheckResult, ...]:
    group = report.metrics.overall
    return (
        _prerequisite("replay", report.extraction_mode == "replay", "replay_required"),
        _prerequisite("components", not report.stub_components, "simulated_components"),
        _prerequisite("metadata", report.run is not None, "run_metadata_missing"),
        _prerequisite(
            "model",
            report.run is not None
            and report.run.mode_reason == "configured_replay"
            and not report.run.extractor_model_id.startswith("stub")
            and report.run.classifier_mode != "stub",
            "replay_model_metadata_required",
        ),
        _prerequisite(
            "cases",
            group.case_count > 0
            and group.case_count == len(report.cases)
            and len({c.case_id for c in report.cases}) == len(report.cases),
            "empty_or_inconsistent_cases",
        ),
        _prerequisite("pipeline_errors", not group.errors, "pipeline_errors_present"),
        *(
            _prerequisite(name, group.rates[name].value == 1, "incomplete_pipeline_coverage")
            for name in ("extraction_coverage", "gate_coverage", "rule_result_coverage")
        ),
    )


def _context(report: EvaluationReport) -> ComparisonContext:
    run = report.run
    if run is None:
        raise GateConfigError("run_metadata_missing")
    return ComparisonContext(
        manifest_sha256=run.manifest_sha256,
        subset=run.subset,
        case_ids=tuple(sorted(c.case_id for c in report.cases)),
        extractor_model_id=run.extractor_model_id,
        prompt_version=run.prompt_version,
        samples=run.samples,
        temperature=run.temperature,
        confidence_threshold=report.metrics.confidence_threshold,
        classifier_mode=run.classifier_mode,
        assessment_date=run.assessment_date,
        redact_addresses=run.redact_addresses,
    )


def baseline_candidate(report: EvaluationReport, source_commit: str) -> Baseline:
    """Prepare reviewable counts from complete replay evidence, never from stub runs.

    The supplied commit must be the reviewed master revision. This function does
    not verify branch ancestry or grant human approvals; the review must do that.
    It returns data only and never writes the shared baseline.json.
    """
    if not all(c.passed for c in _readiness(report)):
        raise GateConfigError("baseline_requires_complete_replay")
    assert report.run is not None
    try:
        return Baseline(
            source_commit=source_commit,
            report_sha256=hashlib.sha256(to_json(report).encode("utf-8")).hexdigest(),
            context=_context(report),
            rates={
                f"{scope}/{name}": RateCounts(numerator=r.numerator, denominator=r.denominator)
                for scope, group in _groups(report.metrics).items()
                for name, r in group.rates.items()
            },
            rule_pack_shas=report.run.rule_pack_shas,
            engine_versions=report.run.engine_versions,
        )
    except ValidationError as exc:
        raise GateConfigError("baseline_context_invalid") from exc


def _bound_checks(
    scope: str, metric: str, value: Fraction | None, check: Threshold
) -> list[CheckResult]:
    results = []
    for criterion, bound in (("min", check.minimum), ("max", check.maximum)):
        if bound is None:
            continue
        passed = value is not None and (
            value >= Fraction(str(bound)) if criterion == "min" else value <= Fraction(str(bound))
        )
        results.append(
            CheckResult(
                scope,
                metric,
                criterion,
                passed,
                "no_observations" if value is None else "ok" if passed else "threshold_exceeded",
                float(value) if value is not None else None,
                bound,
            )
        )
    return results


def check_metrics(
    metrics: EvaluationMetrics,
    policy: Policy,
    baseline_rates: Mapping[str, RateCounts] | None = None,
) -> tuple[CheckResult, ...]:
    """Diagnostic numeric checks only; use evaluate() for a release decision.

    Bounds are inclusive. all_tiers checks pooled + clean + scan + photo separately;
    an empty required scope is a failure, never silently skipped. Exact rational
    arithmetic keeps equality at the pp budget from flapping due to float rounding.
    """
    groups = _groups(metrics)
    results: list[CheckResult] = []
    for metric, check in policy.checks.items():
        names = tuple(f"{metric}.{n.value}" for n in check.fields) or (metric,)
        for scope in _scopes(check):
            group = groups[scope]
            for name in names:
                rate = group.rates.get(name)
                value = (
                    Fraction(group.cassette_missing)
                    if metric == "cassette_missing" and group.case_count
                    else Fraction(rate.numerator, rate.denominator)
                    if rate is not None and rate.denominator
                    else None
                )
                results.extend(_bound_checks(scope, name, value, check))
                if check.max_regression_pp is not None:
                    base = (baseline_rates or {}).get(f"{scope}/{name}")
                    delta = (
                        (value - Fraction(base.numerator, base.denominator)) * PERCENT_SCALE
                        if value is not None and base is not None and base.denominator > 0
                        else None
                    )
                    passed = delta is not None and delta <= Fraction(str(check.max_regression_pp))
                    results.append(
                        CheckResult(
                            scope,
                            name,
                            "max_regression_pp",
                            passed,
                            "baseline_or_observations_missing"
                            if delta is None
                            else "ok"
                            if passed
                            else "regression_exceeded",
                            float(delta) if delta is not None else None,
                            check.max_regression_pp,
                            base.numerator / base.denominator
                            if base is not None and base.denominator
                            else None,
                        )
                    )
    return tuple(results)


def evaluate(
    report: EvaluationReport, policy: Policy, baseline: Baseline | None = None
) -> GateResult:
    """Release decision: reviewed policy + comparable replay evidence + numeric checks.

    Missing baseline/context, empty scopes, incomplete coverage, stub components and
    draft policy all fail closed. Pack/engine identifiers may change: detecting those
    regressions is the purpose of comparison, so they are recorded but not equated.
    """
    checks = [
        _prerequisite("policy", policy.status == "approved", "policy_review_pending"),
        *_readiness(report),
        _prerequisite(
            "subset",
            report.run is not None and report.run.subset == policy.subset,
            "policy_subset_mismatch",
        ),
    ]
    comparable = False
    if baseline is not None:
        try:
            comparable = _context(report) == baseline.context
        except (GateConfigError, ValidationError):
            comparable = False
        checks.append(_prerequisite("baseline_context", comparable, "baseline_context_mismatch"))
    elif any(c.max_regression_pp is not None for c in policy.checks.values()):
        checks.append(_prerequisite("baseline_context", False, "baseline_missing"))
    checks.extend(
        check_metrics(report.metrics, policy, baseline.rates if comparable and baseline else None)
    )
    return GateResult(all(c.passed for c in checks), policy.status, tuple(checks))


def result_json(result: GateResult) -> str:
    """Safe gate.json payload; no source YAML, input documents or raw field values."""
    return json.dumps(asdict(result), sort_keys=True, indent=2, allow_nan=False) + "\n"


def result_markdown(result: GateResult) -> str:
    """Point-estimate decision with pp explicitly labelled; no CI-based thresholds."""
    lines = [
        "# Evaluation quality gate",
        "",
        f"Result: **{'PASS' if result.passed else 'FAIL'}**. "
        f"Policy status: **{result.policy_status}**.",
        "Numeric bounds are inclusive; regression values and limits use percentage points (pp).",
        "Rates are proportions (0.02 = 2%); cassette_missing is a case count.",
        "A draft or a simulated/incomplete run cannot pass.",
        "",
        "| Scope | Metric | Criterion | Actual | Limit | Status | Reason |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for c in result.checks:
        actual = f"{c.actual:.6g}" if c.actual is not None else "N/A"
        limit = f"{c.limit:g}" if c.limit is not None else "-"
        lines.append(
            f"| {c.scope} | {c.metric} | {c.criterion} | {actual} | {limit} | "
            f"{'PASS' if c.passed else 'FAIL'} | {c.reason} |"
        )
    return "\n".join(lines) + "\n"


def write_result(result: GateResult, output_dir: Path) -> tuple[Path, Path]:
    """Write UTF-8 gate.json/gate.md alongside the separate measurement reports."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path, markdown_path = output_dir / "gate.json", output_dir / "gate.md"
    json_path.write_text(result_json(result), encoding="utf-8")
    markdown_path.write_text(result_markdown(result), encoding="utf-8")
    return json_path, markdown_path
