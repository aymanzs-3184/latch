"""Report structure, explicit simulation warnings, deterministic output and no PII."""

import json
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from latch.contracts import Outcome
from latch.evaluation.report import (
    ExtractionMode,
    RunMetadata,
    build_report,
    to_json,
    to_markdown,
    to_summary,
    write_report,
)

from .metric_cases import RULE, result
from .test_metrics import with_clauses


def test_report_keeps_counts_intervals_and_safe_case_rule_rows(tmp_path: Path):
    a = result("a", actual=Outcome.BREACH)
    b = result("b", tier="scan")
    report = build_report([b, a], extraction_mode="replay", tolerance_band_case_ids=[])
    json_path, markdown_path = write_report(report, tmp_path)
    assert json_path.name == "report.json" and markdown_path.name == "report.md"
    payload = json.loads(json_path.read_text("utf-8"))
    assert payload["schema_version"] == 1
    assert payload["extraction_mode"] == "replay"
    assert payload["stub_components"] == []
    rate = payload["metrics"]["overall"]["rates"]["false_flag_rate"]
    assert (rate["numerator"], rate["denominator"], rate["value"]) == (1, 2, 0.5)
    assert len(rate["ci95"]) == 2
    assert [c["case_id"] for c in payload["cases"]] == ["a", "b"]
    assert payload["cases"][0]["rules"][0]["actual"] == "breach"
    assert payload["metrics"]["by_tier"]["photo"]["rates"]["extraction_accuracy"]["value"] is None
    text = markdown_path.read_text("utf-8")
    for heading in [
        "Overall",
        "Field accuracy by tier",
        "By tier",
        "By source",
        "By era",
        "Tier / source / era",
        "Rule outcomes",
        "Tolerance-band",
        "Classifier",
        "Attempt latency",
        "Worst cases",
    ]:
        assert heading in text
    assert "50.00% (1/2)" in text
    assert "N/A (0 observations)" in text
    assert "95% CI" in text


def test_reports_are_reproducible_without_clock_or_machine_paths():
    a, b = result("a"), result("b")
    first = build_report([a, b], extraction_mode="replay")
    second = build_report([b, a], extraction_mode="replay")
    assert to_json(first) == to_json(second)
    assert to_markdown(first) == to_markdown(second)


def test_stub_warning_and_cassette_missing_are_prominent():
    a = result()
    assert a.extraction is not None and a.determination is not None
    a = replace(
        a,
        extraction=a.extraction.model_copy(update={"model_id": "stub-vlm@fixture"}),
        determination=a.determination.model_copy(update={"rule_pack_sha": "stub"}),
    )
    # Even contradictory caller metadata cannot hide obvious stub output IDs.
    report = build_report([a], extraction_mode="replay", stub_components=["text_layer"])
    assert report.stub_components == ("engine", "extractor", "text_layer")
    assert "SIMULATED COMPONENTS" in to_markdown(report)
    assert "not evidence of real model performance" in to_markdown(report)
    empty_stub = build_report([], extraction_mode="stub")
    assert empty_stub.stub_components == ("extractor",)
    failed = replace(
        result(),
        extraction=None,
        assisted_extraction=None,
        determination=None,
        error="cassette_missing",
        error_stage="extract",
    )
    text = to_markdown(build_report([failed], extraction_mode="replay"))
    assert "Missing cassettes: **1**" in text
    assert "cassette_missing" in text
    assert "missing" in text


def test_no_lease_text_pii_values_or_file_paths_are_exported():
    a = with_clauses(result())
    secret = "PRIVATE_NAME_PHONE_AND_ADDRESS_934778"
    a = replace(
        a,
        case=a.case.model_copy(update={"pii": [secret], "document": f"C:/private/{secret}.pdf"}),
        clauses=tuple(c.model_copy(update={"text": secret}) for c in a.clauses),
        error=f"provider failed: {secret}",
        error_stage=secret,
    )
    report = build_report([a], extraction_mode="stub")
    for text in [to_json(report), to_markdown(report)]:
        assert secret not in text
        assert "Ordinary cleaning terms" not in text
        assert "The bond will not be returned" not in text
        assert "520.00" not in text
        assert "2080.00" not in text
        assert "C:/private" not in text
        assert "pipeline_error" in text


def test_malformed_case_and_rule_ids_cannot_inject_report_content():
    secret = "<script>private-name</script>|\n"
    a = result(case_id=secret)
    assert a.determination is not None
    expected = a.case.expected_rules[RULE]
    rule = a.determination.results[0].model_copy(update={"rule_id": secret})
    a = replace(
        a,
        case=a.case.model_copy(update={"expected_rules": {secret: expected}}),
        determination=a.determination.model_copy(update={"results": (rule,)}),
    )
    report = build_report([a], extraction_mode="replay")
    assert secret not in to_json(report)
    assert "private-name" not in to_markdown(report)
    assert "id-" in to_json(report)


def test_worst_cases_are_limited_to_twenty_unique_cases_with_errors_first():
    cases = [result(f"case-{i:02d}", actual=Outcome.BREACH) for i in range(25)]
    cases.append(replace(result("broken"), determination=None, error="document_missing"))
    text = to_markdown(build_report(cases, extraction_mode="stub"))
    rows = [
        line
        for line in text.split("## Worst cases (up to 20)")[1].splitlines()
        if line.startswith("| ")
    ][2:]
    assert len(rows) == 20
    assert rows[0].startswith("| broken |")
    assert len({line.split("|")[1].strip() for line in rows}) == 20


def test_unknown_tolerance_labels_are_not_displayed_as_zero_false_flags():
    report = build_report([result()], extraction_mode="replay")
    text = to_markdown(report)
    assert "membership was not supplied" in text
    assert "Not inferred from engine outputs" in text
    assert json.loads(to_json(report))["metrics"]["tolerance_band"] is None


def test_bad_mode_and_unknown_stub_component_are_rejected():
    with pytest.raises(ValueError, match="explicit"):
        build_report([], extraction_mode=cast(ExtractionMode, "unknown"))
    with pytest.raises(ValueError, match="unknown stub"):
        build_report([], extraction_mode="stub", stub_components=["secret string"])


def test_run_metadata_and_terminal_summary_do_not_expose_unsafe_identifiers():
    secret = "PRIVATE MODEL\n|<script>"
    metadata = RunMetadata(
        manifest_sha256="a" * 64,
        subset="all",
        mode_reason="configured_replay",
        extractor_model_id=secret,
        prompt_version="extract_v1",
        samples=3,
        temperature=0.2,
        classifier_mode="keywords",
        assessment_date="2026-09-30",
        redact_addresses=False,
        rule_pack_shas=("b" * 64,),
        engine_versions=(secret,),
    )
    report = build_report([result()], extraction_mode="replay", run=metadata)
    for text in (to_json(report), to_markdown(report), to_summary(report)):
        assert secret not in text and "PRIVATE MODEL" not in text
        assert "a" * 64 in text
    assert "## Overall" in to_summary(report)
    assert "## Field accuracy" not in to_summary(report)
    assert to_markdown(report).startswith(to_summary(report).rstrip())
