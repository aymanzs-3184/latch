"""Single-case orchestration, with offline ports and no DB/queue."""

import asyncio
import hashlib
import threading
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest

from corpus.schema import ManifestCase
from latch import classifier, extraction, privacy, rules
from latch.config import Settings
from latch.config.classifier import ClassifierSettings
from latch.config.evaluation import EvaluationSettings
from latch.config.extraction import ExtractionSettings
from latch.config.rules import RulesSettings
from latch.contracts import (
    FIXTURES_DIR,
    Clause,
    ClauseCategory,
    ClauseId,
    ClauseLabel,
    Determination,
    DocumentRef,
    ExtractedField,
    Fact,
    FieldName,
    LeaseExtraction,
    Mode,
    PageText,
    RedactionResult,
    RenderedDocument,
    Risk,
    Timeline,
    TimelineInput,
)
from latch.evaluation import Components, run_case
from latch.evaluation.runner import ASSESSMENT_DATE
from latch.extraction.errors import (
    CassetteMissing,
    NotALease,
    UnreadableDocument,
    VlmUnavailable,
)

ROOT = Path(__file__).resolve().parents[3]
PDF = (FIXTURES_DIR / "lease_sample.pdf").read_bytes()
PDF_SHA = hashlib.sha256(PDF).hexdigest()


class RecordingPorts:
    """Six offline fakes, recording data flow and injecting stage failures."""

    model_id = "runner-test"
    prompt_version = "extract_v1"
    rule_pack_sha = "stub"

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.documents: list[DocumentRef] = []
        self.changes: dict[FieldName, ExtractedField] = {}
        self.failure: tuple[str, Exception] | None = None
        self.facts: dict[str, Fact] = {}
        self.classifier_thread: int | None = None
        self.empty_pages = False
        self.mismatched_pages = False
        self.wrong_document_id = False

    def visit(self, stage: str) -> None:
        self.calls.append(stage)
        if self.failure is not None and self.failure[0] == stage:
            raise self.failure[1]

    def components(self) -> Components:
        return Components(self, self, self, self, self, self)

    async def read(self, doc: DocumentRef, data: bytes) -> RenderedDocument:
        self.visit("render")
        self.documents.append(doc)
        assert data == PDF
        return RenderedDocument(
            pages=()
            if self.empty_pages
            else (PageText(page=1, source="pdf_text_layer", text="PRIVATE TEST SENTINEL"),),
            page_images_png=() if self.mismatched_pages else (b"original-image",),
        )

    def redact(self, pages: Sequence[PageText]) -> RedactionResult:
        self.visit("redact")
        assert pages[0].text == "PRIVATE TEST SENTINEL"
        return RedactionResult(
            pages=(PageText(page=1, source="pdf_text_layer", text="[PERSON_1]"),), spans=()
        )

    def paint(self, images_png: Sequence[bytes], result: RedactionResult) -> tuple[bytes, ...]:
        self.visit("paint")
        assert images_png == (b"original-image",)
        assert result.pages[0].text == "[PERSON_1]"
        return (b"redacted-image",)

    async def extract(
        self, doc: DocumentRef, page_images_png: Sequence[bytes], pages: Sequence[PageText]
    ) -> LeaseExtraction:
        self.visit("extract")
        assert page_images_png == (b"redacted-image",)
        assert pages[0].text == "[PERSON_1]"
        raw = (FIXTURES_DIR / "extraction_ok.json").read_text(encoding="utf-8")
        x = LeaseExtraction.model_validate_json(raw)
        return x.model_copy(
            update={
                "document_id": x.document_id if self.wrong_document_id else doc.document_id,
                "fields": x.fields | self.changes,
            }
        )

    def segment(self, doc: DocumentRef, pages: Sequence[PageText]) -> list[Clause]:
        self.visit("segment")
        assert pages[0].text == "[PERSON_1]"
        return [
            Clause(
                clause_id=ClauseId("c0000"),
                document_id=doc.document_id,
                ordinal=0,
                text=pages[0].text,
            )
        ]

    def classify(self, clauses: Sequence[Clause]) -> list[ClauseLabel]:
        self.visit("classify")
        self.classifier_thread = threading.get_ident()
        assert clauses[0].text == "[PERSON_1]"
        return [
            ClauseLabel(
                clause_id=clauses[0].clause_id,
                category=ClauseCategory.OTHER,
                risk=Risk.OK,
                category_scores={c: float(c == ClauseCategory.OTHER) for c in ClauseCategory},
                risk_score=0.0,
                model_id=self.model_id,
            )
        ]

    def determine(
        self,
        document_id: UUID,
        facts: Mapping[str, Fact],
        timeline: Timeline,
        labels: Sequence[ClauseLabel],
        *,
        mode: Mode = "production",
    ) -> Determination:
        self.visit("rules")
        self.facts = dict(facts)
        assert labels[0].clause_id == ClauseId("c0000")
        return Determination(
            document_id=document_id,
            timeline=timeline,
            mode=mode,
            results=(),
            flags=(),
            rule_pack_sha=self.rule_pack_sha,
            engine_version="test",
        )


def field(name: FieldName, value: str | None, confidence: float) -> ExtractedField:
    return ExtractedField(name=name, value=value, confidence=confidence, source="model")


def install_document(case: ManifestCase, out: Path) -> ManifestCase:
    """Use a known fixture PDF for port tests, not the manifest's real document bytes."""
    target = out / case.document
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(PDF)
    return case.model_copy(update={"document_sha256": PDF_SHA})


@pytest.fixture
def case(tmp_path: Path) -> ManifestCase:
    line = (ROOT / "corpus/tests/fixtures/manifest_small.jsonl").read_text("utf-8").splitlines()[0]
    return install_document(ManifestCase.model_validate_json(line), tmp_path)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        evaluation=EvaluationSettings(corpus_out=tmp_path),
        extraction=ExtractionSettings(mode="stub"),
        classifier=ClassifierSettings(mode="stub"),
        rules=RulesSettings(mode="stub"),
    )


async def test_port_order_redaction_and_evaluation_mode(case, settings):
    fake = RecordingPorts()
    loop_thread = threading.get_ident()
    result = await run_case(case, fake.components(), settings)

    assert result.error is None
    assert result.error_stage is None
    assert fake.calls == ["render", "redact", "paint", "extract", "segment", "classify", "rules"]
    assert fake.classifier_thread != loop_thread
    assert result.determination is not None
    assert result.determination.mode == "evaluation"
    assert result.determination.timeline.assessment_date == ASSESSMENT_DATE
    assert result.clauses[0].ordinal == 0
    assert result.labels[0].clause_id == result.clauses[0].clause_id
    assert fake.documents[0].sha256 == PDF_SHA
    assert fake.documents[0].raw_key == ""
    assert list(result.timings_ms) == [
        "read_document",
        "render",
        "redact",
        "extract",
        "gate",
        "classify",
        "rules",
    ]
    assert all(ms >= 0 for ms in result.timings_ms.values())


async def test_only_gated_fields_are_answered_raw_mistakes_are_preserved(case, settings):
    fake = RecordingPorts()
    fake.changes = {
        FieldName.RENT_AMOUNT: field(FieldName.RENT_AMOUNT, "999.00", 0.99),
        FieldName.BOND_AMOUNT: field(FieldName.BOND_AMOUNT, "3000.00", 0.84),
        # A confident "absent" agreement must also be confirmed, as in production.
        FieldName.AGREEMENT_DATE: field(FieldName.AGREEMENT_DATE, None, 0.99),
        FieldName.END_DATE: field(FieldName.END_DATE, "2027-01-01", 0.2),
    }
    result = await run_case(case, fake.components(), settings)

    assert result.error is None
    assert result.gated == [FieldName.BOND_AMOUNT, FieldName.AGREEMENT_DATE, FieldName.END_DATE]
    assert result.extraction is not None
    assert result.assisted_extraction is not None
    raw = result.extraction.fields
    assisted = result.assisted_extraction.fields
    assert raw[FieldName.BOND_AMOUNT].value == "3000.00"
    assert raw[FieldName.AGREEMENT_DATE].value is None
    assert raw[FieldName.END_DATE].value == "2027-01-01"
    assert all(f.source == "model" for f in raw.values())
    assert assisted[FieldName.RENT_AMOUNT].value == "999.00"
    assert assisted[FieldName.RENT_AMOUNT].source == "model"
    for name in result.gated:
        assert assisted[name].value == case.truth_fields[name]
        assert assisted[name].source == "user"
        assert assisted[name].confidence == 1.0
    assert fake.facts["rent_amount"] == Decimal("999.00")
    assert fake.facts["bond_amount"] == Decimal("2080.00")
    assert "end_date" not in fake.facts
    assert result.determination is not None
    assert result.determination.timeline.agreement_date == date(2026, 9, 1)


@pytest.mark.parametrize("threshold,confidence,gated", [(0.85, 0.85, False), (0.9, 0.85, True)])
async def test_configured_gate_threshold_including_exact_boundary(
    case, settings, threshold, confidence, gated
):
    fake = RecordingPorts()
    fake.changes[FieldName.BOND_AMOUNT] = field(FieldName.BOND_AMOUNT, "3000.00", confidence)
    s = settings.model_copy(
        update={"extraction": ExtractionSettings(confidence_threshold=threshold)}
    )
    result = await run_case(case, fake.components(), s)
    assert result.error is None
    assert (FieldName.BOND_AMOUNT in result.gated) is gated
    assert fake.facts["bond_amount"] == Decimal("2080.00" if gated else "3000.00")


async def test_timeline_preserves_user_event_dates(case, settings):
    timeline = TimelineInput(
        notice_date=date(2026, 4, 1),
        increase_effective_date=date(2026, 8, 1),
        bond_paid_date=date(2026, 3, 1),
        bond_lodged_date=date(2026, 3, 5),
    )
    result = await run_case(
        case.model_copy(update={"truth_timeline": timeline}),
        RecordingPorts().components(),
        settings,
    )
    assert result.determination is not None
    for name in type(timeline).model_fields:
        assert getattr(result.determination.timeline, name) == getattr(timeline, name)


async def test_ids_and_determinations_are_reproducible_and_case_specific(case, settings):
    fake = RecordingPorts()
    a = await run_case(case, fake.components(), settings)
    b = await run_case(case, fake.components(), settings)
    other = await run_case(
        case.model_copy(update={"case_id": "different-case"}), fake.components(), settings
    )
    assert a.determination is not None and b.determination is not None
    assert a.determination.model_dump_json() == b.determination.model_dump_json()
    assert other.determination is not None
    assert other.determination.document_id != a.determination.document_id
    assert fake.documents[0].case_id == fake.documents[1].case_id
    assert fake.documents[2].case_id != fake.documents[0].case_id


@pytest.mark.parametrize(
    "stage,exception,code,error_stage",
    [
        ("render", UnreadableDocument("private text"), "unreadable_document", "render"),
        ("extract", NotALease("private text"), "not_a_lease", "extract"),
        ("extract", CassetteMissing("private key"), "cassette_missing", "extract"),
        ("extract", VlmUnavailable("private text"), "vlm_unavailable", "extract"),
        ("paint", RuntimeError("private text"), "pipeline_error", "redact"),
        ("classify", RuntimeError("private text"), "pipeline_error", "classify"),
        ("rules", RuntimeError("private text"), "pipeline_error", "rules"),
    ],
)
async def test_stage_failures_are_safe_and_stop_later_ports(
    case, settings, *, stage, exception, code, error_stage, caplog
):
    fake = RecordingPorts()
    fake.failure = (stage, exception)
    result = await run_case(case, fake.components(), settings)
    assert result.error == code
    assert result.error_stage == error_stage
    assert result.determination is None
    assert fake.calls[-1] == stage
    assert error_stage in result.timings_ms
    assert "private" not in caplog.text
    assert (result.extraction is not None) == (error_stage in {"classify", "rules"})


@pytest.mark.parametrize("empty,mismatched", [(True, False), (False, True)])
async def test_unusable_render_never_reaches_extraction(case, settings, empty, mismatched):
    fake = RecordingPorts()
    fake.empty_pages = empty
    fake.mismatched_pages = mismatched
    result = await run_case(case, fake.components(), settings)
    assert result.error == "unreadable_document"
    assert fake.calls == ["render"]


@pytest.mark.parametrize("bad", ["missing", "hash", "outside", "absolute"])
async def test_document_problems_fail_before_components(case, settings, tmp_path, bad):
    if bad == "missing":
        (tmp_path / case.document).unlink()
        expected = "document_missing"
    elif bad == "hash":
        (tmp_path / case.document).write_bytes(b"different file")
        expected = "document_hash_mismatch"
    else:
        document = "../outside.pdf" if bad == "outside" else str(tmp_path / case.document)
        case = case.model_copy(update={"document": document})
        expected = "invalid_document_path"
    fake = RecordingPorts()
    result = await run_case(case, fake.components(), settings)
    assert result.error == expected
    assert result.error_stage == "read_document"
    assert fake.calls == []


@pytest.mark.parametrize("missing", ["key", "required_null"])
async def test_missing_truth_does_not_silently_confirm_a_field(case, settings, missing):
    fake = RecordingPorts()
    truth = dict(case.truth_fields)
    name = FieldName.BOND_AMOUNT if missing == "key" else FieldName.AGREEMENT_DATE
    fake.changes[name] = field(name, None, 0.1)
    if missing == "key":
        del truth[name]
    else:
        truth[name] = None
    result = await run_case(
        case.model_copy(update={"truth_fields": truth}), fake.components(), settings
    )
    assert result.error == "missing_truth"
    assert result.error_stage == "gate"
    assert "rules" not in fake.calls


async def test_wrong_extraction_document_id_is_rejected(case, settings):
    fake = RecordingPorts()
    fake.wrong_document_id = True
    result = await run_case(case, fake.components(), settings)
    assert result.error == "invalid_extraction"
    assert "rules" not in fake.calls


async def test_task_cancellation_propagates(case, settings):
    started = asyncio.Event()

    class WaitingReader:
        async def read(self, doc: DocumentRef, data: bytes) -> RenderedDocument:
            started.set()
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

    components = replace(RecordingPorts().components(), text_layer=WaitingReader())
    task = asyncio.create_task(run_case(case, components, settings))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_committed_manifest_runs_with_factory_stubs(settings, tmp_path):
    """Exercise all 360 records (120 leases x 3 tiers) with a substituted fixture PDF.

    The manifest is read unchanged; only each in-memory document hash is replaced
    to describe the fixture bytes. No corpus outputs, oracle or answer key are regenerated.
    """
    components = Components(
        text_layer=extraction.build_text_layer(settings),
        redactor=privacy.build_redactor(settings),
        extractor=extraction.build_extractor(settings),
        segmenter=extraction.build_segmenter(settings),
        classifier=classifier.build_classifier(settings),
        engine=rules.build_engine(settings),
    )
    lines = (ROOT / "corpus/manifest.jsonl").read_text(encoding="utf-8").splitlines()
    cases = [ManifestCase.model_validate_json(line) for line in lines if line.strip()]
    assert len(cases) == 360
    for committed in cases:
        case = install_document(committed, tmp_path)
        result = await run_case(case, components, settings)
        assert result.error is None, (case.case_id, result.error)
        assert result.determination is not None
        assert result.determination.mode == "evaluation"
        assert result.case.truth_fields == committed.truth_fields
        assert result.case.expected_rules == committed.expected_rules


async def test_real_rule_engine_accepts_runner_facts_and_evaluation_mode(case, settings):
    """Check the current real pack's public port without asserting legal accuracy."""
    s = settings.model_copy(update={"rules": RulesSettings(mode="real")})
    engine = rules.build_engine(s)
    components = replace(RecordingPorts().components(), engine=engine)
    result = await run_case(case, components, s)
    assert result.error is None
    assert result.determination is not None
    assert result.determination.mode == "evaluation"
    assert result.determination.rule_pack_sha == engine.rule_pack_sha
    assert result.determination.results
    assert all(r.reason_code != "disabled" for r in result.determination.results)
