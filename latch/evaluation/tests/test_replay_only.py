"""Real replay extraction cannot call a model service or silently become a stub."""

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from latch import extraction
from latch.config import Settings
from latch.evaluation.__main__ import main
from latch.evaluation.harness import evaluate
from latch.extraction.vlm import RecordingClient

from .test_harness import command_args
from .test_runner import PDF_SHA

MODEL_ID = "artificial-replay-test"


class ScriptedClient:
    """Artificial fixed readings; no model/network. Never committed as real cassettes."""

    model_id = MODEL_ID

    async def complete_json(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "is_residential_rental_agreement": True,
            "rent_amount": {"as_printed": "$2,686.67", "page": 1},
            "rent_period": "calendar_month",
            "bond_amount": {"as_printed": "$3,500.00", "page": 1},
            "agreement_date": {"as_printed": "2024-03-01", "page": 1},
            "start_date": {"as_printed": "2024-03-15", "page": 1},
            "end_date": {"as_printed": "2025-03-14", "page": 1},
        }


@pytest.fixture
async def recordings(batch: Settings, tmp_path: Path) -> Settings:
    directory = tmp_path / "cassettes"
    client = RecordingClient(ScriptedClient(), directory, "extract_v1")
    for i in range(3):
        await client.complete_json(
            images_png=(), page_texts=(), prompt="", schema={}, temperature=0.2,
            sample_index=i, document_sha256=PDF_SHA,
        )  # fmt: skip
    return batch.model_copy(
        update={
            "extraction": batch.extraction.model_copy(
                update={
                    "model_id": MODEL_ID,
                    "cassette_dir": directory,
                    "prompt_version": "extract_v1",
                }
            )
        }
    )


@pytest.fixture(autouse=True)
def no_live_factory(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("offline evaluation constructed a live model client")

    monkeypatch.setattr(extraction, "OpenAIClient", forbidden)


async def test_replay_with_artificial_recordings_and_disabled_sockets(recordings):
    # Real ReplayClient/extractor over a golden PDF, not corpus performance evidence.
    report = await evaluate(recordings, mode="replay")
    assert report.extraction_mode == "replay" and report.stub_components == ()
    assert report.metrics.overall.case_count == 3
    assert report.metrics.overall.errors == {}
    assert report.metrics.overall.rates["extraction_coverage"].value == 1


@pytest.mark.parametrize("change", ["model", "prompt", "empty_directory"])
async def test_model_prompt_or_missing_recording_never_falls_back(recordings, tmp_path, change):
    updates = {
        "model": {"model_id": "new-model-must-be-recorded"},
        "prompt": {"prompt_version": "extract_v99"},
        "empty_directory": {"cassette_dir": tmp_path / "no-cassettes"},
    }[change]
    settings = recordings.model_copy(
        update={"extraction": recordings.extraction.model_copy(update=updates)}
    )
    report = await evaluate(settings)
    assert report.extraction_mode == "replay"
    assert report.stub_components == ()
    # An unknown prompt fails before reading cassettes; it must still fail closed.
    error = "pipeline_error" if change == "prompt" else "cassette_missing"
    assert report.metrics.overall.errors == {error: 3}
    assert report.metrics.overall.cassette_missing == (0 if change == "prompt" else 3)
    assert report.metrics.overall.rates["extraction_accuracy"].value == 0


async def test_partial_recordings_keep_successes_and_missing_cases_visible(recordings):
    settings = recordings
    manifest = settings.evaluation.manifest_path
    rows = [json.loads(line) for line in manifest.read_text("utf-8").splitlines()]
    document = settings.evaluation.corpus_out / rows[1]["document"]
    variant = document.read_bytes() + b"\n% second synthetic document\n"
    document.write_bytes(variant)
    rows[1]["document_sha256"] = hashlib.sha256(variant).hexdigest()
    manifest.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    report = await evaluate(settings)
    assert report.metrics.overall.errors == {"cassette_missing": 1}
    assert report.metrics.overall.rates["extraction_coverage"].numerator == 2
    assert [c.error for c in report.cases] == [None, "cassette_missing", None]
    assert report.stub_components == () and report.extraction_mode == "replay"


def test_replay_command_returns_one_and_persists_missing_cassette_diagnostics(batch, tmp_path):
    args = command_args(batch, tmp_path)
    args += [
        "--mode",
        "replay",
        "--model-id",
        "new-model",
        "--cassette-dir",
        str(tmp_path / "none"),
    ]
    assert main(args) == 1
    payload = json.loads((tmp_path / "report/report.json").read_text("utf-8"))
    assert payload["extraction_mode"] == "replay"
    assert payload["metrics"]["overall"]["cassette_missing"] == 3
    assert payload["stub_components"] == []
