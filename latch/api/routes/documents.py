"""POST /v1/documents, POST /v1/documents/{id}/checks, DELETE /v1/documents/{id}."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Response

from latch.contracts import (
    CreateDocumentRequest,
    CreateDocumentResponse,
    JobStatus,
    JobView,
    ProblemDetail,
    Stage,
    StartCheckRequest,
)
from latch.db import repo
from latch.db.models import DocumentStatus
from latch.jobs import clock, queue
from latch.privacy.purge import purge_document

from ..deps import CaseDep, DepsDep, NewCaseDep, SettingsDep, SmDep, limit_documents_per_ip
from ..errors import ApiError
from ..ratelimit import enforce_check_limits

router = APIRouter(prefix="/v1/documents", tags=["documents"])

NOT_FOUND = ApiError(404, "not_found", "Not found")
# One check per document: a check costs real money, and re-running the same file gives the
# same answer. To try again, the student uploads again.
ALREADY_CHECKED = ApiError(409, "already_processed", "This document has already been checked.")


RATE_LIMITED: dict[int | str, dict[str, Any]] = {
    429: {"model": ProblemDetail, "description": "rate_limited (see Retry-After)"},
}
OVER_BUDGET: dict[int | str, dict[str, Any]] = {
    503: {"model": ProblemDetail, "description": "over_budget: daily check budget used up"},
}


@router.post(
    "",
    status_code=201,
    name="create_document",
    dependencies=[Depends(limit_documents_per_ip)],
    responses=RATE_LIMITED,
)
async def create_document(
    body: CreateDocumentRequest, case_id: NewCaseDep, sm: SmDep, deps: DepsDep, s: SettingsDep
) -> CreateDocumentResponse:
    purge_after = datetime.now(UTC) + timedelta(days=s.privacy.derived_retention_days)
    doc = await repo.create_document(sm, case_id, body, purge_after, document_id=uuid4())
    upload = deps.store.presign_put(
        doc.raw_key, body.content_type, body.size_bytes, s.api.presign_expiry_s
    )
    return CreateDocumentResponse(document_id=doc.id, upload=upload)


@router.post(
    "/{document_id}/checks",
    status_code=202,
    name="start_check",
    responses={**RATE_LIMITED, **OVER_BUDGET},
)
async def start_check(
    document_id: UUID,
    body: StartCheckRequest,
    *,
    case_id: CaseDep,
    sm: SmDep,
    deps: DepsDep,
    s: SettingsDep,
) -> JobView:
    doc = await repo.document_for_case(sm, document_id, case_id)
    if doc is None:
        raise NOT_FOUND
    if doc.status is not DocumentStatus.AWAITING_UPLOAD:
        raise ALREADY_CHECKED
    size = await deps.store.head(doc.raw_key)
    if size is None:
        raise ApiError(409, "upload_missing", "The upload has not finished.")
    if size != doc.size_bytes:
        raise ApiError(409, "upload_mismatch", "The uploaded file is not the declared size.")
    await enforce_check_limits(sm, case_id, s.api)  # 503 over_budget / 429 rate_limited
    if not await repo.claim_for_check(sm, doc.id):  # lost a race with another request
        raise ALREADY_CHECKED
    job_id = await queue.enqueue_check(sm, doc.id, body, clock.assessment_date(s.core.timezone))
    return JobView(
        job_id=job_id,
        document_id=doc.id,
        status=JobStatus.QUEUED,
        stage=Stage.RENDER,
        poll_after_ms=2000,
    )


@router.delete("/{document_id}", status_code=204, name="delete_document")
async def delete_document(
    document_id: UUID, case_id: CaseDep, sm: SmDep, deps: DepsDep
) -> Response:
    if await repo.document_for_case(sm, document_id, case_id) is None:
        raise NOT_FOUND
    await purge_document(sm, deps.store, document_id, reason="user_request")
    return Response(status_code=204)
