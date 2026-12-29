"""Static contracts for an inert GitLab proposal, not a substitute for GitLab CI lint."""

import yaml

from .metric_cases import ROOT


def test_ci_proposal_requires_readiness_and_docker_and_does_not_allow_failure():
    proposal = ROOT / "latch/evaluation/ci/eval-gate.proposed.yml"
    job = yaml.safe_load(proposal.read_text("utf-8"))["eval-gate"]
    root = yaml.safe_load((ROOT / ".gitlab-ci.yml").read_text("utf-8"))
    # The proposal resolves its templates/stage against the real current configuration.
    assert all(parent in root for parent in job["extends"])
    assert job["stage"] in root["stages"]
    assert job["tags"] == ["docker"] and job["allow_failure"] is False
    assert job["rules"] == [
        {
            "if": '$LATCH_DOCKER_RUNNER == "1" && $LATCH_EVAL_GATE_READY == "1"',
            "when": "on_success",
        },
        {"when": "never"},
    ]
    assert job["script"] == ["make eval-ci"]
    assert job["artifacts"]["when"] == "always"
    assert job["artifacts"]["paths"] == ["eval_out/ci/"]


def test_ci_make_entry_includes_mutants_manifest_comparison_and_strict_gating():
    text = (ROOT / "mk/evaluation.mk").read_text("utf-8")
    target = text.split("eval-ci: eval-provenance", maxsplit=1)[1]
    assert "test_gate_catches_broken_rule.py" in target
    assert "--manifest corpus/out/ci-regenerated-manifest.jsonl" in target
    assert "compare-manifests --generated corpus/out/ci-regenerated-manifest.jsonl" in target
    assert '$(MAKE) eval EVAL_SUBSET=ci EVAL_ARGS="--mode replay --gate' in target
    assert "--baseline-candidate" not in target
