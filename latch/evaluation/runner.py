"""Run one labelled document through the checking ports, without a DB or queue."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from time import perf_counter
from typing import Final
from uuid import UUID, uuid5

from corpus.schema import ManifestCase
from latch.config import Settings
from latch.contracts import (
    Clause,
    ClauseLabel,
    Determination,
    DocumentRef,
    FieldName,
    LeaseExtraction,
    ports,
)
from latch.jobs import logic

# After the corpus's latest agreement date, and independent of the machine's clock.
ASSESSMENT_DATE: Final = date(2026, 9, 30)
NAMESPACE: Final = UUID("75877596-772f-5a62-826e-b31f09378ec7")
_COMPONENT_ERRORS: Final = {
    "NotALease": "not_a_lease",
    "UnreadableDocument": "unreadable_document",
    "CassetteMissing": "cassette_missing",
    "VlmUnavailable": "vlm_unavailable",
}


@dataclass(frozen=True, slots=True)
class Components:
    """Only the six in-process checking ports; no stores, sessionmaker or worker."""

    text_layer: ports.TextLayerReader
    redactor: ports.Redactor
    extractor: ports.Extractor
    segmenter: ports.Segmenter
    classifier: ports.ClauseClassifier
    engine: ports.RuleEngine


@dataclass(frozen=True, slots=True)
class CaseResult:
    """Raw model output and assisted judgement, plus per-stage elapsed milliseconds.

    ``extraction`` is NEVER corrected with the answer key. ``assisted_extraction``
    replaces only gated fields, simulating student answers. ``clauses`` retain the
    segmenter's ordinals so later metrics can align labels with manifest clauses.
    Error codes contain no exception messages or document contents.
    """

    case: ManifestCase
    extraction: LeaseExtraction | None
    gated: list[FieldName]
    determination: Determination | None
    labels: list[ClauseLabel]
    error: str | None
    timings_ms: dict[str, float]
    assisted_extraction: LeaseExtraction | None = None
    clauses: tuple[Clause, ...] = ()
    error_stage: str | None = None


class _CaseFailure(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@contextmanager
def _timed(timings: dict[str, float], stage: str) -> Iterator[None]:
    start = perf_counter()
    try:
        yield
    finally:
        timings[stage] = (perf_counter() - start) * 1000


def _document_bytes(case: ManifestCase, root: Path) -> bytes:
    root = root.resolve()
    path = (root / case.document).resolve()
    if not path.is_relative_to(root) or Path(case.document).is_absolute():
        raise _CaseFailure("invalid_document_path")
    try:
        data = path.read_bytes()
    except FileNotFoundError as exc:
        raise _CaseFailure("document_missing") from exc
    except OSError as exc:
        raise _CaseFailure("document_unreadable") from exc
    if hashlib.sha256(data).hexdigest() != case.document_sha256:
        raise _CaseFailure("document_hash_mismatch")
    return data


async def run_case(case: ManifestCase, components: Components, settings: Settings) -> CaseResult:
    """Check one case offline when supplied offline ports, in evaluation mode.

    Uses production's gate and timeline helpers. Only gated values are answered
    from truth, including explicit nulls for absent optional fields. Confident
    mistakes remain mistakes. Dates use ASSESSMENT_DATE; money stays in Decimal
    dollars via the contracts. Timings include failed stages, in milliseconds.

    Expected component failures and unexpected exceptions become safe per-case
    error codes so a later harness can continue. Task cancellation propagates.
    The caller selects components; this runner never builds a live model client.
    """
    extraction: LeaseExtraction | None = None
    assisted: LeaseExtraction | None = None
    gated: list[FieldName] = []
    clauses: tuple[Clause, ...] = ()
    labels: list[ClauseLabel] = []
    determination: Determination | None = None
    timings: dict[str, float] = {}
    error: str | None = None
    error_stage: str | None = None
    stage = "read_document"
    try:
        with _timed(timings, stage):
            data = _document_bytes(case, settings.evaluation.corpus_out)
            doc = DocumentRef(
                document_id=uuid5(NAMESPACE, case.case_id),
                case_id=uuid5(NAMESPACE, f"case:{case.case_id}"),
                raw_key="",
                content_type=case.content_type,
                sha256=case.document_sha256,
            )

        stage = "render"
        with _timed(timings, stage):
            rendered = await components.text_layer.read(doc, data)
            if not rendered.pages or len(rendered.pages) != len(rendered.page_images_png):
                raise _CaseFailure("unreadable_document")

        stage = "redact"
        with _timed(timings, stage):
            redacted = components.redactor.redact(rendered.pages)
            images = components.redactor.paint(rendered.page_images_png, redacted)

        stage = "extract"
        with _timed(timings, stage):
            extraction = await components.extractor.extract(doc, images, redacted.pages)
            if extraction.document_id != doc.document_id:
                raise _CaseFailure("invalid_extraction")

        stage = "gate"
        with _timed(timings, stage):
            threshold = settings.extraction.confidence_threshold
            gated = logic.gate_fields(extraction, threshold)
            if any(name not in case.truth_fields for name in gated):
                raise _CaseFailure("missing_truth")
            assisted = extraction.with_answers({name: case.truth_fields[name] for name in gated})
            if assisted.fields[FieldName.AGREEMENT_DATE].value is None:
                raise _CaseFailure("missing_truth")

        stage = "classify"
        with _timed(timings, stage):
            clauses = tuple(components.segmenter.segment(doc, redacted.pages))
            labels = await asyncio.to_thread(components.classifier.classify, clauses)

        stage = "rules"
        with _timed(timings, stage):
            timeline = logic.build_timeline(
                assisted, threshold, case.truth_timeline, assessment_date=ASSESSMENT_DATE
            )
            determination = components.engine.determine(
                doc.document_id, assisted.facts(threshold), timeline, labels, mode="evaluation"
            )
    except Exception as exc:
        # Like jobs.errors, map by class name instead of importing component internals.
        error = (
            exc.code
            if isinstance(exc, _CaseFailure)
            else _COMPONENT_ERRORS.get(type(exc).__name__, "pipeline_error")
        )
        error_stage = stage

    return CaseResult(
        case=case,
        extraction=extraction,
        gated=gated,
        determination=determination,
        labels=labels,
        error=error,
        timings_ms=timings,
        assisted_extraction=assisted,
        clauses=clauses,
        error_stage=error_stage,
    )
