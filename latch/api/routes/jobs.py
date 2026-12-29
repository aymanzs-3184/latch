"""GET /v1/jobs/{id}, GET /v1/jobs/{id}/review, POST /v1/jobs/{id}/answers."""

from uuid import UUID

from fastapi import APIRouter

from latch.contracts import (
    FIELD_KINDS,
    FIELD_OPTIONS,
    AnswersRequest,
    AuditEvent,
    FieldKind,
    FieldName,
    JobStatus,
    JobView,
    ReviewField,
    ReviewView,
    canonical,
)
from latch.db import repo
from latch.db.models import Job
from latch.jobs import logic, queue
from latch.jobs.stages import page_image_key

from ..deps import CaseDep, DepsDep, SettingsDep, SmDep
from ..errors import ApiError

router = APIRouter(prefix="/v1/jobs", tags=["jobs"])

NOT_FOUND = ApiError(404, "not_found", "Not found")
TERMINAL = {JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.NEEDS_INPUT}


def _view(job: Job) -> JobView:
    poll = 0 if job.status in TERMINAL else (1000 if job.status is JobStatus.RUNNING else 2000)
    return JobView(
        job_id=job.id,
        document_id=job.document_id,
        status=job.status,
        stage=job.stage,
        determination_id=job.determination_id,
        error_code=job.error_code,
        poll_after_ms=poll,
    )


@router.get("/{job_id}", name="get_job")
async def get_job(job_id: UUID, case_id: CaseDep, sm: SmDep) -> JobView:
    job = await repo.job_for_case(sm, job_id, case_id)
    if job is None:
        raise NOT_FOUND
    return _view(job)


@router.get("/{job_id}/review", name="get_review")
async def get_review(
    job_id: UUID, case_id: CaseDep, sm: SmDep, deps: DepsDep, s: SettingsDep
) -> ReviewView:
    job = await repo.job_for_case(sm, job_id, case_id)
    if job is None:
        raise NOT_FOUND
    if job.status is not JobStatus.NEEDS_INPUT:
        raise ApiError(409, "not_awaiting_input", "This check is not waiting for answers.")
    x = await repo.load_extraction(sm, job.document_id)
    if x is None:
        raise ApiError(409, "not_awaiting_input", "This check is not waiting for answers.")
    out = []
    for name in logic.gate_fields(x, s.extraction.confidence_threshold):
        f = x.fields[name]
        page = f.bbox.page if f.bbox else 1
        kind = FIELD_KINDS[name]
        out.append(
            ReviewField(
                name=name,
                kind=kind,
                proposed_value=f.value,
                confidence=f.confidence,
                page_image_url=deps.store.presign_get(page_image_key(job.document_id, page)),
                bbox=f.bbox,
                options=_options(name) if kind is FieldKind.ENUM else None,
            )
        )
    return ReviewView(job_id=job.id, fields=tuple(out))


@router.post("/{job_id}/answers", status_code=202, name="post_answers")
async def post_answers(
    job_id: UUID,
    body: AnswersRequest,
    *,
    case_id: CaseDep,
    sm: SmDep,
    deps: DepsDep,
    s: SettingsDep,
) -> JobView:
    job = await repo.job_for_case(sm, job_id, case_id)
    if job is None:
        raise NOT_FOUND
    if job.status is not JobStatus.NEEDS_INPUT:
        raise ApiError(409, "not_awaiting_input", "This check is not waiting for answers.")
    x = await repo.load_extraction(sm, job.document_id)
    under_review = set(logic.gate_fields(x, s.extraction.confidence_threshold)) if x else set()
    unknown = set(body.answers) - under_review
    if unknown:
        raise ApiError(
            422, "unknown_field", "Answer only the fields under review.", ", ".join(sorted(unknown))
        )
    clean: dict[str, str | None] = {}
    for name, value in body.answers.items():
        if value is None:
            if name is FieldName.AGREEMENT_DATE:
                raise ApiError(422, "invalid_value", "agreement_date is required.", name.value)
            clean[name.value] = None
            continue
        try:
            clean[name.value] = canonical(name, value)
        except ValueError:
            raise ApiError(
                422, "invalid_value", "That value could not be read.", name.value
            ) from None
    if not await queue.submit_answers(sm, job.id, clean):
        raise ApiError(409, "not_awaiting_input", "This check is not waiting for answers.")
    await deps.audit.record(
        AuditEvent(
            event_type="gate_answer",
            document_id=job.document_id,
            job_id=job.id,
            payload={
                "fields": {
                    k: {
                        "value": v,
                        "previous_confidence": x.fields[FieldName(k)].confidence if x else None,
                    }
                    for k, v in clean.items()
                }
            },
        )
    )
    fresh = await repo.job_for_case(sm, job_id, case_id)
    assert fresh is not None
    return _view(fresh)


def _options(name: FieldName) -> tuple[str, ...]:
    """The values an enum field may take (rent_period: week, fortnight, calendar_month)."""
    return tuple(v.value for v in FIELD_OPTIONS[name])
