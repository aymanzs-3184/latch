"""Batch selection, error accounting, offline factories and the command's exit status."""

import asyncio
import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest
from pydantic import SecretStr

from latch import classifier, extraction, privacy, rules
from latch.config import Settings
from latch.config.classifier import ClassifierSettings
from latch.config.rules import RulesSettings
from latch.contracts import LeaseExtraction
from latch.evaluation.__main__ import main
from latch.evaluation.harness import (
    HarnessError,
    RequestedMode,
    build_components,
    evaluate,
    load_manifest,
    offline_settings,
    run_cases,
    select_cases,
)

from .metric_cases import BASE
from .test_runner import ROOT, RecordingPorts


def test_committed_manifest_all_and_ci_counts_and_fingerprint():
    manifest = load_manifest(ROOT / "corpus/manifest.jsonl")
    # 120 leases x clean/scan/photo (P4); the CI subset is 60 leases in every tier.
    every, ci = select_cases(manifest.cases, "all"), select_cases(manifest.cases, "ci")
    assert len(every) == 360 and len(ci) == 180
    for tier in ("clean", "scan", "photo"):
        assert sum(c.tier == tier for c in every) == 120
        assert sum(c.tier == tier for c in ci) == 60
    assert (
        manifest.sha256
        == hashlib.sha256(
            (ROOT / "corpus/manifest.jsonl").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
    )


def test_manifest_fingerprint_is_stable_between_windows_and_linux(batch):
    path = batch.evaluation.manifest_path
    original = path.read_bytes().replace(b"\r\n", b"\n")
    path.write_bytes(original)
    first = load_manifest(path)
    path.write_bytes(original.replace(b"\n", b"\r\n"))
    second = load_manifest(path)
    assert first == second


@pytest.mark.parametrize(
    ("text", "code"),
    [("\n  \n", "manifest_empty"), ("{bad json PRIVATE SENTINEL}", "manifest_invalid")],
)
def test_bad_manifest_never_copies_input_into_error(tmp_path, text, code):
    path = tmp_path / "bad.jsonl"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(HarnessError, match=f"^{code}$"):
        load_manifest(path)


def test_duplicate_ids_are_rejected_even_outside_selected_subset(batch):
    path = batch.evaluation.manifest_path
    with path.open("a", encoding="utf-8") as stream:
        stream.write(path.read_text("utf-8").splitlines()[1] + "\n")
    with pytest.raises(HarnessError, match="duplicate_case_id"):
        load_manifest(path)


def test_unreadable_manifest_and_empty_ci_subset(tmp_path):
    with pytest.raises(HarnessError, match="manifest_unreadable"):
        load_manifest(tmp_path / "missing.jsonl")
    with pytest.raises(HarnessError, match="selected_subset_empty"):
        select_cases([BASE.model_copy(update={"ci_subset": False})], "ci")


async def test_batch_keeps_failed_middle_record_and_runs_later_cases(batch):
    manifest = load_manifest(batch.evaluation.manifest_path)
    (batch.evaluation.corpus_out / "case-1.pdf").unlink()
    fake = RecordingPorts()
    results = await run_cases(manifest.cases, fake.components(), batch)
    assert [r.case.case_id for r in results] == ["case-0", "case-1", "case-2"]
    assert [r.error for r in results] == [None, "document_missing", None]
    assert len(fake.documents) == 2


async def test_batch_cancellation_propagates(batch, monkeypatch):
    fake = RecordingPorts()

    async def cancelled(*args: object, **kwargs: object) -> LeaseExtraction:
        raise asyncio.CancelledError

    monkeypatch.setattr(fake, "extract", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await run_cases(
            load_manifest(batch.evaluation.manifest_path).cases, fake.components(), batch
        )


@pytest.mark.parametrize("incoming_mode", ["live", "record"])
def test_offline_selection_strips_keys_and_dangerous_modes(batch, incoming_mode):
    original = batch.model_copy(
        update={
            "extraction": batch.extraction.model_copy(
                update={
                    "mode": incoming_mode,
                    "api_key": SecretStr("PRIVATE_KEY"),
                    "model_id": "v1",
                }
            ),
            "classifier": ClassifierSettings(mode="llm", llm_api_key=SecretStr("PRIVATE_KEY")),
            "rules": RulesSettings(mode="stub"),
        }
    )
    safe, mode, reason = offline_settings(original, "auto", "keywords")
    assert safe.extraction.mode == mode == "replay"
    assert reason == "configured_replay"
    assert safe.extraction.api_key is None and safe.classifier.llm_api_key is None
    assert safe.classifier.mode == "keywords" and safe.classifier.llm_offline
    assert safe.rules.mode == "real" and safe.core.env == "test"
    assert original.extraction.mode == incoming_mode and original.extraction.api_key is not None


def test_auto_bootstrap_and_explicit_replay_require_different_inputs(batch):
    safe, mode, reason = offline_settings(batch, "auto", "keywords")
    assert safe.extraction.mode == "replay"  # real reader/segmenter, even during bootstrap
    assert mode == "stub" and reason == "model_id_not_configured"
    with pytest.raises(HarnessError, match="replay_requires_model_id"):
        offline_settings(batch, "replay", "keywords")
    with pytest.raises(HarnessError, match="mode_invalid"):
        offline_settings(batch, cast(RequestedMode, "live"), "keywords")
    with pytest.raises(HarnessError, match="offline_settings_required"):
        build_components(batch, "stub")


def test_factories_receive_only_offline_modes_with_real_reader_and_segmenter(batch, monkeypatch):
    seen = {}
    fake = RecordingPorts()

    def factory(name: str) -> Callable[[Settings], RecordingPorts]:
        def build(settings: Settings) -> RecordingPorts:
            seen[name] = settings
            return fake

        return build

    for module, name in [
        (extraction, "build_text_layer"),
        (extraction, "build_extractor"),
        (extraction, "build_segmenter"),
        (classifier, "build_classifier"),
        (privacy, "build_redactor"),
        (rules, "build_engine"),
    ]:
        monkeypatch.setattr(module, name, factory(name))
    safe, mode, _ = offline_settings(batch, "auto", "keywords")
    build_components(safe, mode)
    assert len(seen) == 6
    assert seen["build_extractor"].extraction.mode == "stub"
    assert seen["build_text_layer"].extraction.mode == "replay"
    assert seen["build_segmenter"].extraction.mode == "replay"
    assert seen["build_classifier"].classifier.mode == "keywords"
    assert seen["build_engine"].rules.mode == "real"


async def test_real_bootstrap_ports_report_only_extractor_as_stub(batch):
    report = await evaluate(batch)
    assert report.metrics.overall.case_count == 3
    assert report.metrics.overall.errors == {}
    assert report.stub_components == ("extractor",)
    assert report.extraction_mode == "stub"
    assert report.run is not None
    assert report.run.classifier_mode == "keywords"
    assert report.run.mode_reason == "model_id_not_configured"
    assert report.run.rule_pack_shas and report.run.rule_pack_shas != ("stub",)


async def test_tolerance_sidecar_is_validated_against_full_manifest_then_intersected(
    batch, tmp_path
):
    path = tmp_path / "labels.json"
    path.write_text('["case-0", "case-1"]', encoding="utf-8")
    report = await evaluate(batch, subset="ci", tolerance_band_path=path)
    assert [c.case_id for c in report.cases] == ["case-0", "case-2"]
    assert report.metrics.tolerance_band is not None
    assert report.metrics.tolerance_band.case_count == 1


@pytest.mark.parametrize("labels", ['["unknown"]', '["case-0", "case-0"]', "{}", "[1]", "invalid"])
async def test_invalid_tolerance_labels_are_not_silently_discarded(batch, tmp_path, labels):
    path = tmp_path / "labels.json"
    path.write_text(labels, encoding="utf-8")
    with pytest.raises(HarnessError, match="tolerance_labels_"):
        await evaluate(batch, tolerance_band_path=path)


def command_args(batch: Settings, tmp_path: Path) -> list[str]:
    return [
        "--manifest", str(batch.evaluation.manifest_path),
        "--corpus-out", str(batch.evaluation.corpus_out),
        "--model-id", "",  # do not inherit a developer's replay model selection
        "--out", str(tmp_path / "report"),
    ]  # fmt: skip


def test_command_prints_stub_warning_and_writes_both_reports(batch, tmp_path, capsys):
    assert main(command_args(batch, tmp_path)) == 0
    stdout = capsys.readouterr().out
    assert "SIMULATED COMPONENTS: extractor" in stdout and "Cases: 3" in stdout
    assert "Quality-gate decisions are reported separately" in stdout
    payload = json.loads((tmp_path / "report/report.json").read_text("utf-8"))
    assert payload["run"]["subset"] == "all"
    assert payload["metrics"]["overall"]["case_count"] == 3
    assert (tmp_path / "report/report.md").is_file()


def test_command_returns_nonzero_but_writes_report_when_document_is_missing(batch, tmp_path):
    (batch.evaluation.corpus_out / "case-1.pdf").unlink()
    assert main(command_args(batch, tmp_path)) == 1
    payload = json.loads((tmp_path / "report/report.json").read_text("utf-8"))
    assert payload["metrics"]["overall"]["errors"] == {"document_missing": 1}
    assert payload["metrics"]["overall"]["case_count"] == 3


def test_command_config_errors_are_safe_and_no_output_is_claimed(batch, tmp_path, capsys, caplog):
    batch.evaluation.manifest_path.write_text("PRIVATE INPUT SENTINEL", encoding="utf-8")
    assert main(command_args(batch, tmp_path)) == 2
    assert not (tmp_path / "report").exists()
    assert "PRIVATE INPUT" not in caplog.text + capsys.readouterr().out
    assert "manifest_invalid" in caplog.text


def test_command_reads_dotenv_but_forces_inherited_live_settings_offline(
    batch, tmp_path, monkeypatch, capsys
):
    engine = rules.build_engine(batch)
    # Reuse a real engine loaded at repo root: evidence paths are repo-relative.
    monkeypatch.setattr(rules, "build_engine", lambda settings: engine)
    (tmp_path / ".env").write_text("LATCH_EXTRACTION__MODEL_ID=dotenv-model\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(Settings.model_config, "env_file", ".env")  # tests switch .env off
    monkeypatch.setenv("LATCH_EXTRACTION__MODE", "live")
    monkeypatch.setenv("LATCH_EXTRACTION__API_KEY", "PRIVATE_KEY_SENTINEL")
    monkeypatch.setenv("LATCH_CLASSIFIER__MODE", "llm")
    monkeypatch.setenv("LATCH_CLASSIFIER__LLM_API_KEY", "PRIVATE_KEY_SENTINEL")

    def forbidden(*args, **kwargs):
        pytest.fail("constructed a live client")

    monkeypatch.setattr(extraction, "OpenAIClient", forbidden)
    monkeypatch.setattr(classifier, "build_llm", forbidden)
    args = command_args(batch, tmp_path)
    index = args.index("--model-id")
    del args[index : index + 2]  # exercise auto + the model selection in dotenv
    monkeypatch.delenv("LATCH_EXTRACTION__MODEL_ID", raising=False)
    assert main(args) == 1  # selected model has no recordings, never falls back to stub
    assert "PRIVATE_KEY_SENTINEL" not in capsys.readouterr().out
    payload = json.loads((tmp_path / "report/report.json").read_text("utf-8"))
    assert payload["extraction_mode"] == "replay"
    assert payload["metrics"]["overall"]["cassette_missing"] == 3
    assert payload["run"]["classifier_mode"] == "keywords"
    assert "PRIVATE_KEY_SENTINEL" not in json.dumps(payload)
