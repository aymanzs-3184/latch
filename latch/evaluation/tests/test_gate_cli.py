"""Gate/candidate command wiring, including refusal to promote bootstrap evidence."""

import json

import pytest
import yaml

from latch.evaluation import __main__ as command
from latch.evaluation.report import EvaluationReport

from .metric_cases import ROOT
from .test_gate import replay_report, unit_policy
from .test_harness import command_args


def test_draft_gate_writes_specific_failures_and_preserves_measurement_reports(batch, tmp_path):
    args = [
        *command_args(batch, tmp_path),
        "--gate",
        "--thresholds",
        str(ROOT / "latch/evaluation/thresholds.proposed.yaml"),
    ]
    assert command.main(args) == 1
    decision = json.loads((tmp_path / "report/gate.json").read_text("utf-8"))
    reasons = {c["reason"] for c in decision["checks"] if not c["passed"]}
    assert {"policy_review_pending", "simulated_components", "baseline_missing"} <= reasons
    assert (tmp_path / "report/report.json").is_file()
    assert (tmp_path / "report/gate.md").is_file()


def test_baseline_candidate_rejects_stub_and_cannot_overwrite_active_baseline(batch, tmp_path):
    candidate = tmp_path / "new.candidate.json"
    args = [
        *command_args(batch, tmp_path),
        "--baseline-candidate",
        str(candidate),
        "--source-commit",
        "1" * 40,
    ]
    assert command.main(args) == 2
    assert not candidate.exists()
    path = tmp_path / "baseline.json"
    path.write_text("keep the reviewed baseline", encoding="utf-8")
    args = [
        *command_args(batch, tmp_path),
        "--baseline-candidate",
        str(path),
        "--source-commit",
        "1" * 40,
    ]
    assert command.main(args) == 2
    assert path.read_text("utf-8") == "keep the reviewed baseline"


def test_complete_hand_built_replay_candidate_is_written_once_without_active_baseline_change(
    tmp_path, monkeypatch
):
    async def fixture_evaluation(*args: object, **kwargs: object) -> EvaluationReport:
        return replay_report()

    monkeypatch.setattr(command, "evaluate", fixture_evaluation)
    candidate = tmp_path / "baseline.candidate.json"
    args = [
        "--out",
        str(tmp_path / "report"),
        "--baseline-candidate",
        str(candidate),
        "--source-commit",
        "1" * 40,
    ]
    assert command.main(args) == 0
    previous = candidate.read_bytes()
    assert command.main(args) == 2
    assert candidate.read_bytes() == previous


def test_gate_command_returns_zero_for_a_passing_in_memory_fixture_only(tmp_path, monkeypatch):
    async def fixture_evaluation(*args: object, **kwargs: object) -> EvaluationReport:
        return replay_report()

    monkeypatch.setattr(command, "evaluate", fixture_evaluation)
    path = tmp_path / "unit-policy.yaml"
    path.write_text(
        yaml.safe_dump(
            unit_policy(false_flag_rate={"max": 0.02}).model_dump(mode="json", by_alias=True)
        ),
        encoding="utf-8",
    )
    assert (
        command.main(["--gate", "--thresholds", str(path), "--out", str(tmp_path / "report")]) == 0
    )
    assert json.loads((tmp_path / "report/gate.json").read_text("utf-8"))["passed"] is True


@pytest.mark.parametrize(
    "args",
    [
        ["--thresholds", "x.yaml"],
        ["--source-commit", "1" * 40],
        ["--baseline-candidate", "x.candidate.json"],
    ],
)
def test_gate_options_cannot_be_silently_ignored(args):
    with pytest.raises(SystemExit) as exc:
        command.main(args)
    assert exc.value.code == 2
