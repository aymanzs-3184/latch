"""Cassette recording (P5.2): the production path, resumable, scored against the manifest."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from corpus import generate
from corpus.inject import load_bank
from corpus.oracle import Oracle
from corpus.schema import ManifestCase
from latch.config import Settings
from latch.config.evaluation import EvaluationSettings
from latch.contracts import FieldName
from latch.evaluation import record
from latch.evaluation.sidecars import load_manifest
from latch.extraction import extractor as extractor_mod
from latch.extraction.errors import CassetteMissing

ROOT = Path(__file__).resolve().parents[3]


class FakeVlm:
    """Answers with the lease's true values as printed; counts its calls."""

    model_id = "fake-vlm"

    def __init__(self, case: ManifestCase, wrong_bond: bool = False) -> None:
        self.case = case
        self.wrong_bond = wrong_bond
        self.calls = 0

    async def complete_json(self, **_: Any) -> dict[str, Any]:
        self.calls += 1
        t = self.case.truth_fields

        def money(v: str | None) -> dict[str, Any]:
            return {"as_printed": f"${Decimal(v):,.2f}" if v else None, "page": 1}

        def day(v: str | None) -> dict[str, Any]:
            return {
                "as_printed": date.fromisoformat(v).strftime("%d/%m/%Y") if v else None,
                "page": 1 if v else None,
            }

        bond = "1.00" if self.wrong_bond else t[FieldName.BOND_AMOUNT]
        return {
            "is_residential_rental_agreement": True,
            "rent_amount": money(t[FieldName.RENT_AMOUNT]),
            "rent_period": t[FieldName.RENT_PERIOD],
            "bond_amount": money(bond),
            "agreement_date": day(t[FieldName.AGREEMENT_DATE]),
            "start_date": day(t[FieldName.START_DATE]),
            "end_date": day(t[FieldName.END_DATE]),
        }


@pytest.fixture
def case_and_settings(tmp_path: Path) -> tuple[ManifestCase, Settings]:
    case = generate.build_case(3, generate.DEFAULT_SEED, Oracle(), load_bank(), tmp_path)
    base = Settings()
    s = base.model_copy(
        update={
            "evaluation": EvaluationSettings(corpus_out=tmp_path),
            "extraction": base.extraction.model_copy(
                # The fake answers in the six-field (extract_v1) shape.
                update={
                    "model_id": "fake-vlm",
                    "cassette_dir": tmp_path / "vlm",
                    "prompt_version": "extract_v1",
                }
            ),
        }
    )
    return case, s


def _patch(monkeypatch: pytest.MonkeyPatch, vlm: FakeVlm) -> list[str]:
    """build_extractor -> a real VlmExtractor around the fake (record writes nothing itself)."""
    modes: list[str] = []

    def build(s: Settings) -> extractor_mod.VlmExtractor:
        modes.append(s.extraction.mode)
        if s.extraction.mode == "replay" and not vlm.calls:
            raise CassetteMissing("none yet")
        return extractor_mod.VlmExtractor(vlm, s.extraction)

    monkeypatch.setattr(record, "build_extractor", build)
    return modes


async def test_a_case_is_recorded_then_scored_against_its_truth(
    case_and_settings: tuple[ManifestCase, Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    case, s = case_and_settings
    vlm = FakeVlm(case)
    modes = _patch(monkeypatch, vlm)
    rec = await record.record_case(case, s, replay_only=False)
    assert modes == ["replay", "record"]
    assert rec.status == "recorded"
    assert vlm.calls == s.extraction.samples
    assert set(rec.correct) == {n.value for n in FieldName}
    assert rec.gated == []  # 3/3 agreement and every value found in the text layer


async def test_a_wrong_value_is_counted_and_the_text_check_gates_it(
    case_and_settings: tuple[ManifestCase, Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    case, s = case_and_settings
    _patch(monkeypatch, FakeVlm(case, wrong_bond=True))
    rec = await record.record_case(case, s, replay_only=False)
    assert rec.wrong == ["bond_amount"]
    assert "bond_amount" in rec.gated  # $1.00 is not printed anywhere: confidence capped


async def test_summary_only_never_calls_the_model(
    case_and_settings: tuple[ManifestCase, Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    case, s = case_and_settings
    vlm = FakeVlm(case)
    modes = _patch(monkeypatch, vlm)
    rec = await record.record_case(case, s, replay_only=True)
    assert rec.status == "cassette_missing"
    assert modes == ["replay"] and vlm.calls == 0


def test_select_takes_one_tier_and_the_ci_subset() -> None:
    cases = load_manifest(ROOT / "corpus" / "manifest.jsonl")
    chosen = record.select(cases, tier="clean", subset="ci", limit=None)
    assert chosen and all(c.tier == "clean" and c.ci_subset for c in chosen)
    assert len(record.select(cases, tier="scan", subset="all", limit=5)) == 5


def test_the_summary_counts_confident_errors_only_outside_the_gate() -> None:
    records: Sequence[record.CaseRecord] = [
        record.CaseRecord("a", "clean", "recorded", correct=["rent_amount"], wrong=["bond_amount"]),
        record.CaseRecord(
            "b", "clean", "replayed", wrong=["end_date"], gated=["end_date"], correct=[]
        ),
        record.CaseRecord("c", "clean", "not_a_lease"),
    ]
    summary = record.summarise(records, model_id="m")
    assert summary["scored"] == 2
    assert summary["confident_errors"] == 1  # a's bond; b's end date went to the student
    assert json.dumps(summary)  # serialisable as written to recording-summary.json
