"""Pure corpus metrics. Raw extraction and assisted rule decisions stay separate."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from statistics import mean
from typing import Final

from latch.classifier.metrics import CategoryReport, category_report, risk_report
from latch.contracts import ClauseCategory, ClauseLabel, FieldName, Outcome, Risk
from latch.jobs.logic import REQUIRED_NON_NULL

from .runner import CaseResult

Z95: Final = 1.959963984540054
TIERS: Final = ("clean", "scan", "photo")
OUTCOMES: Final = tuple(o.value for o in Outcome)
STAGES: Final = ("read_document", "render", "redact", "extract", "gate", "classify", "rules")
ERROR_CODES: Final = frozenset(
    {
        "not_a_lease",
        "unreadable_document",
        "cassette_missing",
        "vlm_unavailable",
        "invalid_document_path",
        "document_missing",
        "document_unreadable",
        "document_hash_mismatch",
        "invalid_extraction",
        "missing_truth",
        "pipeline_error",
        "determination_missing",
        "invalid_determination_mode",
    }
)
RULE_RATES: Final = (
    "false_flag_rate",
    "recall_injected",
    "rule_precision",
    "rule_outcome_accuracy",
    "rule_version_accuracy",
    "rule_result_coverage",
)
FIELD_RATES: Final = ("extraction_accuracy", "assisted_extraction_accuracy", "confident_error_rate")
GROUP_RATES: Final = (
    *RULE_RATES,
    *FIELD_RATES,
    "gate_precision",
    "gate_recall",
    "abstention_rate",
    "occlusion_handling",
    "pipeline_error_rate",
    "extraction_coverage",
    "gate_coverage",
    "classifier_alignment",
    "classifier_category_accuracy",
    "classifier_review_precision",
    "classifier_review_recall",
    "classifier_review_false_flag",
    *(f"{metric}.{name.value}" for metric in FIELD_RATES for name in FieldName),
)


def wilson_interval(numerator: int, denominator: int) -> tuple[float, float] | None:
    """Two-sided Wilson 95% interval for binomial counts; no observations -> None."""
    if denominator < 0 or not 0 <= numerator <= denominator:
        raise ValueError("require 0 <= numerator <= denominator")
    if not denominator:
        return None
    p = numerator / denominator
    adjustment = 1 + Z95**2 / denominator
    centre = (p + Z95**2 / (2 * denominator)) / adjustment
    radius = Z95 * math.sqrt(p * (1 - p) / denominator + Z95**2 / (4 * denominator**2)) / adjustment
    return max(0.0, centre - radius), min(1.0, centre + radius)


@dataclass(frozen=True, slots=True)
class Rate:
    """A proportion in [0,1], its exact counts and Wilson interval. None means N/A."""

    numerator: int
    denominator: int
    value: float | None = field(init=False)
    ci95: tuple[float, float] | None = field(init=False)

    def __post_init__(self) -> None:
        interval = wilson_interval(self.numerator, self.denominator)
        object.__setattr__(self, "ci95", interval)
        object.__setattr__(
            self, "value", self.numerator / self.denominator if self.denominator else None
        )


class _Counts:
    def __init__(self) -> None:
        self.n: Counter[str] = Counter()
        self.d: Counter[str] = Counter()

    def add(self, name: str, success: bool, *, eligible: bool = True) -> None:
        if eligible:
            self.n[name] += int(success)
            self.d[name] += 1

    def rates(self, names: Iterable[str]) -> dict[str, Rate]:
        return {name: Rate(self.n[name], self.d[name]) for name in names}


@dataclass(frozen=True, slots=True)
class RuleObservation:
    """One expected case/rule pair. Missing output is not the outcome not_assessed."""

    case_id: str
    rule_id: str
    expected: str
    actual: str | None
    expected_version: int | None
    actual_version: int | None


def case_error(result: CaseResult) -> str | None:
    """Return a safe error code, including incomplete or wrong-mode determinations."""
    if result.error is not None:
        return result.error if result.error in ERROR_CODES else "pipeline_error"
    if result.determination is None:
        return "determination_missing"
    return None if result.determination.mode == "evaluation" else "invalid_determination_mode"


def rule_observations(result: CaseResult) -> tuple[RuleObservation, ...]:
    """Pair only rules with independent expectations; failed cases have missing outputs."""
    if result.determination is not None and case_error(result) is None:
        ids = [r.rule_id for r in result.determination.results]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate actual rule ids make scoring ambiguous")
    actual = (
        {str(r.rule_id): r for r in result.determination.results}
        if result.determination is not None and case_error(result) is None
        else {}
    )
    return tuple(
        RuleObservation(
            case_id=result.case.case_id,
            rule_id=str(rule_id),
            expected=gold.outcome.value,
            actual=actual[rule_id].outcome.value if rule_id in actual else None,
            expected_version=gold.rule_version,
            actual_version=actual[rule_id].rule_version if rule_id in actual else None,
        )
        for rule_id, gold in sorted(result.case.expected_rules.items())
    )


@dataclass(frozen=True, slots=True)
class RuleMetrics:
    rates: dict[str, Rate]
    confusion: tuple[tuple[int, ...], ...]
    missing_by_expected: dict[str, int]


def _rules(rows: Sequence[RuleObservation]) -> RuleMetrics:
    counts = _Counts()
    confusion: Counter[tuple[str, str]] = Counter()
    missing: Counter[str] = Counter()
    for row in rows:
        available = row.actual is not None
        breach = row.actual == Outcome.BREACH.value
        positive = row.expected == Outcome.BREACH.value
        counts.add("false_flag_rate", breach, eligible=not positive)
        counts.add("recall_injected", breach, eligible=positive)
        counts.add("rule_precision", positive, eligible=breach)
        counts.add("rule_outcome_accuracy", available and row.actual == row.expected)
        counts.add(
            "rule_version_accuracy", available and row.actual_version == row.expected_version
        )
        counts.add("rule_result_coverage", available)
        if row.actual is None:
            missing[row.expected] += 1
        else:
            confusion[row.expected, row.actual] += 1
    return RuleMetrics(
        rates=counts.rates(RULE_RATES),
        confusion=tuple(tuple(confusion[a, b] for b in OUTCOMES) for a in OUTCOMES),
        missing_by_expected={outcome: missing[outcome] for outcome in OUTCOMES},
    )


@dataclass(frozen=True, slots=True)
class ClassifierMetrics:
    """Corpus diagnostics only, not the classifier's independently labelled benchmark."""

    category: CategoryReport | None
    category_precision: dict[str, Rate]
    category_recall: dict[str, Rate]
    risk_auprc: float | None


def _clause_pairs(result: CaseResult) -> list[tuple[ClauseCategory, Risk, ClauseLabel]]:
    # Corpus ordinals index its selected extra terms, not the segmenter's full lease.
    # Match unique text only. OCR/redaction changes and ambiguous duplicates stay unaligned.
    gold_counts = Counter(" ".join(c.text.split()) for c in result.case.clauses)
    predicted = defaultdict(list)
    for clause in result.clauses:
        predicted[" ".join(clause.text.split())].append(clause)
    label_counts = Counter(label.clause_id for label in result.labels)
    labels = {label.clause_id: label for label in result.labels}
    pairs: list[tuple[ClauseCategory, Risk, ClauseLabel]] = []
    for gold in result.case.clauses:
        key = " ".join(gold.text.split())
        candidates = predicted[key]
        if gold_counts[key] == 1 and len(candidates) == 1:
            clause_id = candidates[0].clause_id
            if label_counts[clause_id] == 1:
                pairs.append((gold.category, gold.risk, labels[clause_id]))
    return pairs


def _classifier(results: Sequence[CaseResult], counts: _Counts) -> ClassifierMetrics:
    pairs: list[tuple[ClauseCategory, Risk, ClauseLabel]] = []
    for result in results:
        aligned = _clause_pairs(result)
        pairs.extend(aligned)
        total = len(result.case.clauses)
        counts.n["classifier_alignment"] += len(aligned)
        counts.d["classifier_alignment"] += total
        counts.n["classifier_category_accuracy"] += sum(g == p.category for g, _, p in aligned)
        counts.d["classifier_category_accuracy"] += total
        if result.case.source == "synthetic":
            counts.n["classifier_review_false_flag"] += sum(
                g == Risk.OK and p.risk == Risk.REVIEW for _, g, p in aligned
            )
            counts.d["classifier_review_false_flag"] += sum(
                c.risk == Risk.OK for c in result.case.clauses
            )
        for _, gold, pred in aligned:
            counts.add(
                "classifier_review_precision",
                gold == Risk.REVIEW,
                eligible=pred.risk == Risk.REVIEW,
            )
        counts.n["classifier_review_recall"] += sum(
            g == Risk.REVIEW and p.risk == Risk.REVIEW for _, g, p in aligned
        )
        counts.d["classifier_review_recall"] += sum(
            c.risk == Risk.REVIEW for c in result.case.clauses
        )

    if not pairs:
        return ClassifierMetrics(None, {}, {}, None)
    category = category_report([g for g, _, _ in pairs], [p.category for _, _, p in pairs])
    precision, recall = {}, {}
    for index, label in enumerate(category["labels"]):
        matrix = category["confusion"]
        tp = matrix[index][index]
        precision[label] = Rate(tp, sum(row[index] for row in matrix))
        recall[label] = Rate(tp, sum(matrix[index]))
    # AUPRC ranks original risk scores; operating-point rates above use actual labels.
    risk = risk_report([g for _, g, _ in pairs], [p.risk_score for _, _, p in pairs], tau=0.5)
    auprc = risk["auprc"]
    return ClassifierMetrics(
        category, precision, recall, float(auprc) if auprc is not None else None
    )


@dataclass(frozen=True, slots=True)
class Latency:
    """Attempted-stage durations in milliseconds, including failed cases."""

    count: int
    mean_ms: float
    p50_ms: float
    p95_ms: float
    max_ms: float


def _latency(values: Sequence[float]) -> Latency:
    ordered = sorted(values)

    def quantile(q: float) -> float:
        pos = (len(ordered) - 1) * q
        low, high = math.floor(pos), math.ceil(pos)
        return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)

    return Latency(len(values), mean(values), quantile(0.5), quantile(0.95), ordered[-1])


def _fields(result: CaseResult, counts: _Counts, threshold: float) -> None:
    raw = result.extraction if result.error != "invalid_extraction" else None
    assisted = result.assisted_extraction
    gate_ran = raw is not None and (assisted is not None or bool(result.gated))
    counts.add("extraction_coverage", raw is not None)
    counts.add("gate_coverage", gate_ran)
    counts.add("abstention_rate", bool(result.gated))
    for name, truth in result.case.truth_fields.items():
        observed = raw.fields.get(name) if raw is not None else None
        answered = assisted.fields.get(name) if assisted is not None else None
        occluded = name in result.case.occluded_fields
        correct = observed is not None and observed.value == truth
        for key in ("extraction_accuracy", f"extraction_accuracy.{name.value}"):
            counts.add(key, correct, eligible=not occluded)
        for key in ("assisted_extraction_accuracy", f"assisted_extraction_accuracy.{name.value}"):
            counts.add(key, answered is not None and answered.value == truth, eligible=not occluded)
        counts.add("occlusion_handling", name in result.gated, eligible=occluded)
        if observed is None or observed.source != "model":
            continue
        gated = name in result.gated
        passed = gate_ran and not gated and observed.confidence >= threshold
        for key in ("confident_error_rate", f"confident_error_rate.{name.value}"):
            counts.add(key, not correct, eligible=passed)
        needs_confirmation = (
            not correct or occluded or (name in REQUIRED_NON_NULL and observed.value is None)
        )
        counts.add("gate_precision", needs_confirmation, eligible=gate_ran and gated)
        counts.add("gate_recall", gated, eligible=gate_ran and needs_confirmation)


@dataclass(frozen=True, slots=True)
class MetricGroup:
    case_count: int
    rates: dict[str, Rate]
    errors: dict[str, int]
    cassette_missing: int
    outcome_confusion: tuple[tuple[int, ...], ...]
    missing_outcomes: dict[str, int]
    unscored_rule_ids: tuple[str, ...]
    classifier: ClassifierMetrics
    latency: dict[str, Latency]


def _group(results: Sequence[CaseResult], threshold: float) -> MetricGroup:
    counts = _Counts()
    errors: Counter[str] = Counter()
    timings: dict[str, list[float]] = defaultdict(list)
    unscored: set[str] = set()
    for result in results:
        error = case_error(result)
        counts.add("pipeline_error_rate", error is not None)
        if error is not None:
            errors[error] += 1
        _fields(result, counts, threshold)
        durations = []
        for stage in STAGES:
            duration = result.timings_ms.get(stage)
            if duration is not None and math.isfinite(duration) and duration >= 0:
                timings[stage].append(duration)
                durations.append(duration)
        if durations:
            timings["total"].append(sum(durations))
        if result.determination is not None:
            unscored.update(
                str(r.rule_id)
                for r in result.determination.results
                if r.rule_id not in result.case.expected_rules
            )
    scored = _rules([row for result in results for row in rule_observations(result)])
    classifier = _classifier(results, counts)
    return MetricGroup(
        case_count=len(results),
        rates=counts.rates(GROUP_RATES) | scored.rates,
        errors=dict(sorted(errors.items())),
        cassette_missing=errors["cassette_missing"],
        outcome_confusion=scored.confusion,
        missing_outcomes=scored.missing_by_expected,
        unscored_rule_ids=tuple(sorted(unscored)),
        classifier=classifier,
        latency={name: _latency(values) for name, values in sorted(timings.items())},
    )


@dataclass(frozen=True, slots=True)
class EvaluationMetrics:
    """All scopes, with no fabricated values for an empty tier or missing gold data."""

    confidence_threshold: float
    outcome_labels: tuple[str, ...]
    overall: MetricGroup
    by_tier: dict[str, MetricGroup]
    by_source: dict[str, MetricGroup]
    by_era: dict[str, MetricGroup]
    by_stratum: dict[str, MetricGroup]
    per_rule: dict[str, RuleMetrics]
    tolerance_band: MetricGroup | None
    tolerance_band_bond: RuleMetrics | None


def compute_metrics(
    results: Sequence[CaseResult],
    *,
    confidence_threshold: float = 0.85,
    tolerance_band_case_ids: Collection[str] | None = None,
) -> EvaluationMetrics:
    """Compute exact plan denominators and Wilson CIs, without I/O or legal arithmetic.

    Failures count as wrong for accuracy/recall, and separately as coverage/errors.
    Missing rules never become not_assessed. Confusion matrices contain only observed
    pairs; missing outputs have separate counters. Gate precision/recall uses model
    errors, occlusion and required absence as confirmation positives.

    Tolerance-band membership MUST come from an independent answer key, never from
    the engine's computed cap. None marks unavailable labels; [] means known-empty.
    """
    if not math.isfinite(confidence_threshold) or not 0 <= confidence_threshold <= 1:
        raise ValueError("confidence threshold must be in [0,1]")
    ids = [r.case.case_id for r in results]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate case ids would double-count observations")
    tolerance_ids = set(tolerance_band_case_ids or ())
    if not tolerance_ids.issubset(ids):
        raise ValueError("tolerance-band ids must belong to the evaluated cases")
    strata: dict[str, list[CaseResult]] = defaultdict(list)
    rules: dict[str, list[RuleObservation]] = defaultdict(list)
    for result in results:
        case = result.case
        strata[f"{case.tier}/{case.source}/{case.era.value}"].append(result)
        for row in rule_observations(result):
            rules[row.rule_id].append(row)
    return EvaluationMetrics(
        confidence_threshold=confidence_threshold,
        outcome_labels=OUTCOMES,
        overall=_group(results, confidence_threshold),
        by_tier={
            tier: _group([r for r in results if r.case.tier == tier], confidence_threshold)
            for tier in TIERS
        },
        by_source={
            source: _group([r for r in results if r.case.source == source], confidence_threshold)
            for source in ("synthetic", "organic")
        },
        by_era={
            era: _group([r for r in results if r.case.era.value == era], confidence_threshold)
            for era in sorted({r.case.era.value for r in results})
        },
        by_stratum={
            key: _group(rows, confidence_threshold) for key, rows in sorted(strata.items())
        },
        per_rule={key: _rules(rows) for key, rows in sorted(rules.items())},
        tolerance_band=(
            _group([r for r in results if r.case.case_id in tolerance_ids], confidence_threshold)
            if tolerance_band_case_ids is not None
            else None
        ),
        tolerance_band_bond=(
            _rules(
                [
                    row
                    for result in results
                    if result.case.case_id in tolerance_ids
                    for row in rule_observations(result)
                    if row.rule_id == "vic.bond.maximum"
                ]
            )
            if tolerance_band_case_ids is not None
            else None
        ),
    )
