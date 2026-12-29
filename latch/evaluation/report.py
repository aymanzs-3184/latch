"""Privacy-safe evaluation reports. No contract text or extracted values are exported."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Collection, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Literal

from latch.contracts import FieldName

from .metrics import (
    STAGES,
    EvaluationMetrics,
    MetricGroup,
    Rate,
    RuleObservation,
    case_error,
    compute_metrics,
    rule_observations,
)
from .runner import CaseResult

ExtractionMode = Literal["stub", "replay", "record", "live"]
COMPONENTS = frozenset({"text_layer", "redactor", "extractor", "segmenter", "classifier", "engine"})
HEADLINE = (
    "extraction_accuracy",
    "assisted_extraction_accuracy",
    "confident_error_rate",
    "gate_precision",
    "gate_recall",
    "abstention_rate",
    "occlusion_handling",
    "false_flag_rate",
    "recall_injected",
    "rule_precision",
    "rule_outcome_accuracy",
    "rule_version_accuracy",
    "pipeline_error_rate",
    "extraction_coverage",
    "gate_coverage",
    "rule_result_coverage",
    "classifier_alignment",
    "classifier_category_accuracy",
    "classifier_review_false_flag",
    "classifier_review_precision",
    "classifier_review_recall",
)


def _identifier(value: str) -> str:
    # Case/rule ids normally contain no prose. Hash malformed ids rather than copying
    # a name, a Markdown link or an HTML fragment into the report.
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value):
        return value
    return "id-" + hashlib.sha256(value.encode()).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class CaseSummary:
    case_id: str
    tier: str
    source: str
    era: str
    error: str | None
    error_stage: str | None
    gated: tuple[str, ...]
    correct_fields: int
    scored_fields: int
    rules: tuple[RuleObservation, ...]


def _case_summary(result: CaseResult) -> CaseSummary:
    raw = result.extraction if result.error != "invalid_extraction" else None
    names = [n for n in result.case.truth_fields if n not in result.case.occluded_fields]
    correct = sum(
        raw is not None and n in raw.fields and raw.fields[n].value == result.case.truth_fields[n]
        for n in names
    )
    rows = tuple(
        RuleObservation(
            case_id=_identifier(row.case_id),
            rule_id=_identifier(row.rule_id),
            expected=row.expected,
            actual=row.actual,
            expected_version=row.expected_version,
            actual_version=row.actual_version,
        )
        for row in rule_observations(result)
    )
    return CaseSummary(
        case_id=_identifier(result.case.case_id),
        tier=result.case.tier,
        source=result.case.source,
        era=result.case.era.value,
        error=case_error(result),
        error_stage=result.error_stage if result.error_stage in STAGES else None,
        gated=tuple(n.value for n in FieldName if n in result.gated),
        correct_fields=correct,
        scored_fields=len(names),
        rules=rows,
    )


@dataclass(frozen=True, slots=True)
class RunMetadata:
    """Reproducibility settings, without keys, URLs, machine paths or lease values."""

    manifest_sha256: str
    subset: Literal["all", "ci"]
    mode_reason: Literal["explicit_stub", "model_id_not_configured", "configured_replay"]
    extractor_model_id: str
    prompt_version: str
    samples: int
    temperature: float
    classifier_mode: Literal["keywords", "stub"]
    assessment_date: str
    redact_addresses: bool
    rule_pack_shas: tuple[str, ...]
    engine_versions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EvaluationReport:
    schema_version: int
    extraction_mode: ExtractionMode
    stub_components: tuple[str, ...]
    metrics: EvaluationMetrics
    cases: tuple[CaseSummary, ...]
    run: RunMetadata | None = None


def build_report(
    results: Sequence[CaseResult],
    *,
    extraction_mode: ExtractionMode,
    stub_components: Collection[str] = (),
    confidence_threshold: float = 0.85,
    tolerance_band_case_ids: Collection[str] | None = None,
    run: RunMetadata | None = None,
) -> EvaluationReport:
    """Build an explicit-mode report; stub runs cannot masquerade as real model evidence.

    The caller must declare all injected stubs. Obvious stub IDs in outputs are also
    detected. No entire CaseResult/ManifestCase is serialized, even for failed cases.
    """
    if extraction_mode not in {"stub", "replay", "record", "live"}:
        raise ValueError("an explicit supported extraction mode is required")
    stubs = set(stub_components)
    if not stubs.issubset(COMPONENTS):
        raise ValueError("unknown stub component")
    if extraction_mode == "stub":
        stubs.add("extractor")
    for result in results:
        if result.extraction is not None and result.extraction.model_id.startswith("stub"):
            stubs.add("extractor")
        if any(label.model_id.startswith("stub") for label in result.labels):
            stubs.add("classifier")
        d = result.determination
        if d is not None and (d.rule_pack_sha == "stub" or "stub" in d.engine_version):
            stubs.add("engine")
    return EvaluationReport(
        schema_version=1,
        extraction_mode=extraction_mode,
        stub_components=tuple(sorted(stubs)),
        metrics=compute_metrics(
            results,
            confidence_threshold=confidence_threshold,
            tolerance_band_case_ids=tolerance_band_case_ids,
        ),
        cases=tuple(_case_summary(r) for r in sorted(results, key=lambda r: r.case.case_id)),
        run=replace(
            run,
            extractor_model_id=_identifier(run.extractor_model_id),
            prompt_version=_identifier(run.prompt_version),
            rule_pack_shas=tuple(_identifier(v) for v in run.rule_pack_shas),
            engine_versions=tuple(_identifier(v) for v in run.engine_versions),
        )
        if run is not None
        else None,
    )


def to_json(report: EvaluationReport) -> str:
    """Deterministic UTF-8-ready JSON, with counts, intervals and safe per-case rows."""
    payload = asdict(report)
    # Expected rule IDs are normally `vic.*`; apply the same ID policy as per-case rows.
    payload["metrics"]["per_rule"] = {
        _identifier(key): value for key, value in payload["metrics"]["per_rule"].items()
    }
    groups = [payload["metrics"]["overall"]]
    for key in ("by_tier", "by_source", "by_era", "by_stratum"):
        groups.extend(payload["metrics"][key].values())
    if payload["metrics"]["tolerance_band"] is not None:
        groups.append(payload["metrics"]["tolerance_band"])
    for group in groups:
        group["unscored_rule_ids"] = [_identifier(v) for v in group["unscored_rule_ids"]]
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"


def _rate(rate: Rate) -> str:
    if rate.value is None or rate.ci95 is None:
        return "N/A (0 observations)"
    low, high = rate.ci95
    return f"{rate.value:.2%} ({rate.numerator}/{rate.denominator}); 95% CI [{low:.2%}, {high:.2%}]"


def _table(group: MetricGroup) -> list[str]:
    return [
        "| Metric | Value |",
        "| --- | --- |",
        *[f"| {name} | {_rate(group.rates[name])} |" for name in HEADLINE],
    ]


def _worst(cases: Sequence[CaseSummary]) -> list[CaseSummary]:
    def key(case: CaseSummary) -> tuple[int, int, str]:
        mismatches = (
            case.scored_fields
            - case.correct_fields
            + sum(
                int(r.actual != r.expected)
                + int(r.actual is None or r.actual_version != r.expected_version)
                for r in case.rules
            )
        )
        return -int(case.error is not None), -mismatches, case.case_id

    return sorted(cases, key=key)[:20]


def _worst_table(cases: Sequence[CaseSummary]) -> list[str]:
    lines = [
        "",
        "## Worst cases (up to 20)",
        "",
        "| Case | Error | Rule | Expected | Actual | Expected version | Actual version | "
        "Gated fields |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for case in _worst(cases):
        bad = [
            r
            for r in case.rules
            if r.actual != r.expected or r.actual is None or r.actual_version != r.expected_version
        ]
        rows: list[RuleObservation | None] = [*bad] if bad else [None]
        for row in rows:
            cells = [
                case.case_id,
                case.error or "none",
                row.rule_id if row else "-",
                row.expected if row else "-",
                row.actual or "missing" if row else "-",
                str(row.expected_version) if row else "-",
                str(row.actual_version) if row else "-",
                ", ".join(case.gated) or "none",
            ]
            lines.append("| " + " | ".join(cells) + " |")
    return lines


def to_summary(report: EvaluationReport) -> str:
    """Terminal-sized headline with mode, counts and Wilson 95% intervals."""
    m = report.metrics
    lines = ["# Evaluation report", "", f"Extraction mode: **{report.extraction_mode}**", ""]
    if report.stub_components:
        lines.extend(
            [
                "**SIMULATED COMPONENTS: " + ", ".join(report.stub_components) + ".**",
                "These are orchestration diagnostics, not evidence of real model performance.",
                "",
            ]
        )
    if report.run is not None:
        run = report.run
        lines.extend(
            [
                f"Subset: **{run.subset}**. Mode selection: **{run.mode_reason}**.",
                f"Extractor: `{run.extractor_model_id}`; prompt: `{run.prompt_version}`; "
                f"samples: {run.samples}; temperature: {run.temperature:g}.",
                f"Classifier: **{run.classifier_mode}** (offline diagnostic baseline). "
                f"Assessment date: {run.assessment_date}.",
                f"Manifest SHA-256: `{run.manifest_sha256}`.",
                "Rule-pack SHA(s): " + (", ".join(run.rule_pack_shas) or "unavailable"),
                "",
            ]
        )
    lines.extend(
        [
            f"Cases: {m.overall.case_count}. Confidence threshold: {m.confidence_threshold:g}.",
            "Raw extraction is unassisted; rule outcomes use gated, student-assisted values.",
            "Rates use point estimates and Wilson 95% intervals. "
            "Quality-gate decisions are reported separately.",
            "Failed/missing outputs count against accuracy and recall; inspect coverage too.",
            "F1 and AUPRC are composite metrics and do not receive binomial Wilson intervals.",
            "",
            "## Overall",
            "",
            *_table(m.overall),
            "",
            f"Missing cassettes: **{m.overall.cassette_missing}**.",
            "Errors: " + (", ".join(f"{k}={v}" for k, v in m.overall.errors.items()) or "none"),
        ]
    )
    return "\n".join(lines) + "\n"


def to_markdown(report: EvaluationReport) -> str:
    """Readable metrics, Wilson CIs, coverage, rule confusion and at most 20 worst cases."""
    m = report.metrics
    lines = [
        to_summary(report).rstrip(),
        "",
        "## Field accuracy by tier",
        "",
        "| Tier | Field | Raw accuracy | Assisted accuracy | Confident errors |",
        "| --- | --- | --- | --- | --- |",
    ]
    for tier, group in m.by_tier.items():
        for name in FieldName:
            values = [
                _rate(group.rates[f"{key}.{name.value}"])
                for key in (
                    "extraction_accuracy",
                    "assisted_extraction_accuracy",
                    "confident_error_rate",
                )
            ]
            lines.append(f"| {tier} | {name.value} | " + " | ".join(values) + " |")
    for title, groups in (
        ("By tier", m.by_tier),
        ("By source", m.by_source),
        ("By era", m.by_era),
        ("Tier / source / era", m.by_stratum),
    ):
        lines.extend(["", f"## {title}", ""])
        for label, group in groups.items():
            lines.extend([f"### {label} ({group.case_count} cases)", "", *_table(group), ""])
    lines.extend(["## Rule outcomes (assisted)", ""])
    for rule_id, metrics in m.per_rule.items():
        lines.extend([f"### {_identifier(rule_id)}", ""])
        lines.extend(f"- {name}: {_rate(rate)}" for name, rate in metrics.rates.items())
        lines.extend(
            [
                "",
                "Rows are expected; columns are actual. Missing outputs are separate.",
                "",
                "| Expected | " + " | ".join(m.outcome_labels) + " | Missing |",
                "| --- | " + " | ".join("---" for _ in m.outcome_labels) + " | --- |",
            ]
        )
        for label, matrix_row in zip(m.outcome_labels, metrics.confusion, strict=True):
            lines.append(
                f"| {label} | "
                + " | ".join(str(v) for v in matrix_row)
                + f" | {metrics.missing_by_expected[label]} |"
            )
        lines.append("")
    unscored = m.overall.unscored_rule_ids
    lines.extend(
        [
            "Unscored rule IDs (no independent expectation): "
            + (", ".join(_identifier(v) for v in unscored) if unscored else "none"),
            "",
            "## Tolerance-band cases",
            "",
        ]
    )
    if m.tolerance_band is None:
        lines.append(
            "N/A: independent tolerance-band membership was not supplied. "
            "Not inferred from engine outputs."
        )
    else:
        lines.extend([f"Cases: {m.tolerance_band.case_count}", "", *_table(m.tolerance_band)])
    if m.tolerance_band_bond is not None:
        lines.extend(
            [
                "",
                "Bond-maximum false flags in independently labelled tolerance cases: "
                + _rate(m.tolerance_band_bond.rates["false_flag_rate"]),
            ]
        )
    classifier = m.overall.classifier
    macro_f1 = classifier.category["macro_f1"] if classifier.category else "N/A"
    auprc = classifier.risk_auprc if classifier.risk_auprc is not None else "N/A"
    lines.extend(
        [
            "",
            "## Classifier diagnostics",
            "",
            "Corpus-only diagnostics. Headline results require the independent labelled test set.",
            "Alignment uses unique whitespace-normalised text, not matching ordinal numbers.",
            "Unmatched clauses remain in coverage/accuracy denominators. "
            "Matched-only F1 is conditional on alignment.",
            f"Matched-clause category macro-F1: {macro_f1}.",
            f"Matched-clause risk AUPRC: {auprc}.",
            "",
            "## Attempt latency (milliseconds)",
            "",
            "| Stage | Attempts | Mean | P50 | P95 | Max |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    )
    for stage, latency in m.overall.latency.items():
        lines.append(
            f"| {stage} | {latency.count} | {latency.mean_ms:.3f} | {latency.p50_ms:.3f} | "
            f"{latency.p95_ms:.3f} | {latency.max_ms:.3f} |"
        )
    lines.extend(_worst_table(report.cases))
    return "\n".join(lines) + "\n"


def write_report(report: EvaluationReport, output_dir: Path) -> tuple[Path, Path]:
    """Write report.json/report.md as UTF-8. The caller chooses a local output directory."""
    json_text, markdown = to_json(report), to_markdown(report)
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path, markdown_path = output_dir / "report.json", output_dir / "report.md"
    json_path.write_text(json_text, encoding="utf-8")
    markdown_path.write_text(markdown, encoding="utf-8")
    return json_path, markdown_path
