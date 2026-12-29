"""Independent-key freshness and answer-key-preserving corpus regeneration."""

import json
import shutil
from pathlib import Path

import pytest

from latch import rules
from latch.config import Settings
from latch.config.rules import RulesSettings
from latch.evaluation.provenance import (
    HEADER,
    ProvenanceError,
    main,
    verify_generated_manifest,
    verify_independent_params,
)

from .metric_cases import ROOT

PARAMS = ROOT / "rulegen/out/independent_params.yaml"
PACK = ROOT / "latch/rules/pack"


def pack_settings(path: Path = PACK) -> Settings:
    return Settings(_env_file=None, rules=RulesSettings(pack_dir=path))


def test_committed_independent_params_match_real_pack_fingerprint():
    original = PARAMS.read_bytes()
    expected = rules.build_engine(pack_settings()).rule_pack_sha
    assert verify_independent_params(pack_settings(), PARAMS) == expected
    assert PARAMS.read_bytes() == original


def test_any_pack_content_change_invalidates_old_independent_key(tmp_path):
    target = tmp_path / "pack"
    shutil.copytree(PACK, target)
    path = target / "vic.bond.maximum.v3.yaml"
    path.write_bytes(path.read_bytes() + b"\n# stale-key negative control\n")
    with pytest.raises(ProvenanceError, match="independent_params_stale"):
        verify_independent_params(pack_settings(target), PARAMS)


def test_windows_and_linux_pack_line_endings_have_the_same_fingerprint(tmp_path):
    target = tmp_path / "pack"
    shutil.copytree(PACK, target)
    for path in target.glob("*.yaml"):
        path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert verify_independent_params(pack_settings(target), PARAMS) == verify_independent_params(
        pack_settings(), PARAMS
    )


@pytest.mark.parametrize(
    "header", ["", HEADER + "bad", HEADER + "0" * 64 + "\n" + HEADER + "0" * 64]
)
def test_missing_malformed_or_duplicate_fingerprint_is_rejected(tmp_path, header):
    path = tmp_path / "key.yaml"
    path.write_text(header + "\n{}\n", encoding="utf-8")
    with pytest.raises(ProvenanceError, match="independent_fingerprint_missing_or_invalid"):
        verify_independent_params(pack_settings(), path)


def test_missing_independent_key_or_empty_pack_is_not_a_passing_check(tmp_path):
    with pytest.raises(ProvenanceError, match="independent_params_unreadable"):
        verify_independent_params(pack_settings(), tmp_path / "missing.yaml")
    empty = tmp_path / "empty-pack"
    empty.mkdir()
    with pytest.raises(ProvenanceError, match="rule_pack_missing_or_empty"):
        verify_independent_params(pack_settings(empty), PARAMS)


def test_public_engine_is_forced_real_without_changing_input_settings():
    settings = pack_settings().model_copy(
        update={"rules": RulesSettings(mode="stub", pack_dir=PACK)}
    )
    assert len(verify_independent_params(settings, PARAMS)) == 64
    assert settings.rules.mode == "stub"


def test_invalid_engine_errors_do_not_leak_exception_contents(tmp_path, monkeypatch, caplog):
    def fail(settings):
        raise RuntimeError("PRIVATE_PARAMETER_SENTINEL")

    monkeypatch.setattr(rules, "build_engine", fail)
    assert main(["check", "--independent-params", str(PARAMS), "--pack-dir", str(PACK)]) == 2
    assert "rule_pack_invalid" in caplog.text
    assert "PRIVATE_PARAMETER_SENTINEL" not in caplog.text


def test_manifest_comparison_accepts_reordering_and_crlf_without_overwriting_expected(
    batch, tmp_path
):
    expected = batch.evaluation.manifest_path
    original = expected.read_bytes()
    rows = expected.read_text("utf-8").splitlines()
    generated = tmp_path / "generated.jsonl"
    generated.write_bytes(("\r\n".join(reversed(rows)) + "\r\n").encode("utf-8"))
    assert verify_generated_manifest(expected, generated) == 3
    assert expected.read_bytes() == original


@pytest.mark.parametrize("change", ["truth", "hash", "ci_flag", "missing_case", "tier"])
def test_generated_manifest_cannot_silently_change_committed_answers_or_pdf_metadata(
    batch, tmp_path, change
):
    expected = batch.evaluation.manifest_path
    rows = [json.loads(line) for line in expected.read_text("utf-8").splitlines()]
    if change == "truth":
        rows[0]["truth_fields"]["bond_amount"] = "999.00"
    elif change == "hash":
        rows[0]["document_sha256"] = "0" * 64
    elif change == "ci_flag":
        rows[0]["ci_subset"] = False
    elif change == "tier":
        rows[0]["tier"] = "scan"
    else:
        rows.pop()
    generated = tmp_path / "generated.jsonl"
    generated.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    with pytest.raises(ProvenanceError, match="generated_manifest_mismatch"):
        verify_generated_manifest(expected, generated)


def test_preflight_command_exposes_only_safe_success_metadata(batch, tmp_path, capsys):
    assert main(["check", "--independent-params", str(PARAMS)]) == 0
    output = json.loads(capsys.readouterr().out)
    assert set(output) == {"event", "pack_fingerprint"}
    assert len(output["pack_fingerprint"]) == 64
    path = batch.evaluation.manifest_path
    assert main(["compare-manifests", "--expected", str(path), "--generated", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["matched_cases"] == 3
