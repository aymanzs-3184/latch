"""One async function per stage. Each returns the next Stage (or raises Pause at GATE).

Phase 0: happy path only; the jobs folder fleshes these out (J2, J3).
"""

import asyncio
import hashlib
from datetime import date
from typing import TYPE_CHECKING

from pydantic import JsonValue

from latch.contracts import (
    AuditEvent,
    FieldName,
    LeaseExtraction,
    ReportContext,
    Stage,
    TimelineInput,
)
from latch.db import repo
from latch.report import served_locale

from . import logic, queue
from .errors import Permanent

if TYPE_CHECKING:
    from .pipeline import StageCtx


class Pause(Exception):  # control flow, not an error
    """Raised by GATE when the student must confirm fields."""


def page_image_key(document_id: object, page: int) -> str:
    return f"derived/{document_id}/page-{page}.png"


async def _extraction(ctx: "StageCtx") -> LeaseExtraction:
    x = await repo.load_extraction(ctx.sm, ctx.doc.document_id)
    if x is None:
        raise Permanent("internal")
    return x


async def render_and_redact(ctx: "StageCtx") -> Stage:
    """One step on purpose: the unredacted text layer exists only in memory."""
    d = ctx.deps
    data = await d.store.get_bytes(ctx.doc.raw_key)
    rendered = await d.text_layer.read(ctx.doc, data)
    result = d.redactor.redact(rendered.pages)
    painted = d.redactor.paint(rendered.page_images_png, result)
    keys = [page_image_key(ctx.doc.document_id, p.page) for p in result.pages]
    for key, png in zip(keys, painted, strict=True):
        await d.store.put_bytes(key, png, "image/png")
    await repo.save_pages(ctx.sm, ctx.doc.document_id, result.pages, keys)
    await repo.set_document_meta(
        ctx.sm,
        ctx.doc.document_id,
        sha256=hashlib.sha256(data).hexdigest(),
        page_count=len(result.pages),
    )
    return Stage.EXTRACT


async def extract(ctx: "StageCtx") -> Stage:
    d = ctx.deps
    pages = await repo.load_pages(ctx.sm, ctx.doc.document_id)
    if not pages:
        raise Permanent("unreadable_document")
    images = [await d.store.get_bytes(page_image_key(ctx.doc.document_id, p.page)) for p in pages]
    x = await d.extractor.extract(ctx.doc, images, pages)
    await repo.save_extraction(ctx.sm, x)
    fields: dict[str, JsonValue] = {
        n.value: {
            "value": f.value,
            "confidence": f.confidence,
            "agreement": f.agreement,
            "found_in_text": f.found_in_text,
            "source": f.source,
        }
        for n, f in x.fields.items()
    }
    await d.audit.record(
        AuditEvent(
            event_type="extraction",
            document_id=ctx.doc.document_id,
            job_id=ctx.job.id,
            payload={"model_id": x.model_id, "prompt_version": x.prompt_version, "fields": fields},
        )
    )
    return Stage.GATE


async def gate(ctx: "StageCtx") -> Stage:
    """Apply the student's answers; pause if anything is still below threshold."""
    job = await queue.get_job(ctx.sm, ctx.job.id)  # reload: answers arrive between runs
    answers_raw = (job.input if job else ctx.job.input).get("answers") or {}
    x = await _extraction(ctx)
    if answers_raw:
        x = x.with_answers({FieldName(k): v for k, v in answers_raw.items()})
        await repo.save_extraction(ctx.sm, x)
    if logic.gate_fields(x, ctx.s.extraction.confidence_threshold):
        raise Pause
    return Stage.CLASSIFY


async def classify(ctx: "StageCtx") -> Stage:
    d = ctx.deps
    pages = await repo.load_pages(ctx.sm, ctx.doc.document_id) or []
    clauses = d.segmenter.segment(ctx.doc, pages)
    labels = await asyncio.to_thread(d.classifier.classify, clauses)  # CPU-bound
    await d.clause_store.save(ctx.doc.document_id, clauses, labels)
    return Stage.RULES


async def rules(ctx: "StageCtx") -> Stage:
    d = ctx.deps
    threshold = ctx.s.extraction.confidence_threshold
    x = await _extraction(ctx)
    timeline = logic.build_timeline(
        x,
        threshold,
        TimelineInput.model_validate(ctx.job.input.get("timeline", {})),
        date.fromisoformat(ctx.job.input["assessment_date"]),
    )
    _, labels = await d.clause_store.load(ctx.doc.document_id)
    det = d.engine.determine(
        ctx.doc.document_id, x.facts(threshold), timeline, labels, mode="production"
    )
    det_id = await d.determination_store.save(ctx.job.id, det)
    if not await queue.set_determination(ctx.sm, ctx.job.id, ctx.worker_id, det_id):
        raise Permanent("internal")
    await d.audit.record(
        AuditEvent(
            event_type="determination",
            document_id=ctx.doc.document_id,
            job_id=ctx.job.id,
            determination_id=det_id,
            payload={
                "rule_pack_sha": det.rule_pack_sha,
                "engine_version": det.engine_version,
                "classifier_model_id": d.classifier.model_id,
                "results": [
                    {"rule_id": r.rule_id, "outcome": r.outcome.value, "reason": r.reason_code}
                    for r in det.results
                ],
                "flag_ids": [f.flag_id for f in det.flags],
            },
        )
    )
    return Stage.REPORT


async def report(ctx: "StageCtx") -> Stage:
    d = ctx.deps
    job = await queue.get_job(ctx.sm, ctx.job.id)
    if job is None or job.determination_id is None:
        raise Permanent("internal")
    det = await d.determination_store.load(job.determination_id)
    if det is None:
        raise Permanent("internal")
    clauses, labels = await d.clause_store.load(ctx.doc.document_id)
    rctx = ReportContext(
        determination=det,
        clauses=tuple(clauses),
        labels=tuple(labels),
        extraction=await _extraction(ctx),
    )
    locale = served_locale(ctx.job.input.get("locale", ctx.s.report.default_locale))
    rep = await d.composer.compose(rctx, locale)
    await repo.put_cached_report(ctx.sm, job.determination_id, locale, rep.model_dump(mode="json"))
    await d.audit.record(
        AuditEvent(
            event_type="report",
            document_id=ctx.doc.document_id,
            job_id=ctx.job.id,
            determination_id=job.determination_id,
            payload={"locale": locale, "verdict": rep.verdict.value, "items": len(rep.items)},
        )
    )
    return Stage.DONE
