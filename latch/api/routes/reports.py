"""GET /v1/reports/{determination_id}?locale=en — composed on demand, cached."""

from uuid import UUID

from fastapi import APIRouter, Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.contracts import Locale, Report, ReportContext
from latch.db import repo
from latch.jobs.wiring import Deps
from latch.report import served_locale

from ..deps import CaseDep, DepsDep, SmDep
from ..errors import ApiError

router = APIRouter(prefix="/v1/reports", tags=["reports"])
SM = async_sessionmaker[AsyncSession]


async def context_for_case(
    sm: SM, deps: Deps, determination_id: UUID, case_id: UUID
) -> ReportContext:
    """What a report is composed from. 404 unless the determination is in `case_id`."""
    row = await repo.determination_for_case(sm, determination_id, case_id)
    if row is None:
        raise ApiError(404, "not_found", "Not found")
    det = await deps.determination_store.load(determination_id)
    x = await repo.load_extraction(sm, row.document_id)
    if det is None or x is None:
        raise ApiError(404, "not_found", "Not found")
    clauses, labels = await deps.clause_store.load(row.document_id)
    return ReportContext(
        determination=det, clauses=tuple(clauses), labels=tuple(labels), extraction=x
    )


async def report_for_case(
    sm: SM, deps: Deps, determination_id: UUID, case_id: UUID, locale: Locale = "en"
) -> Report:
    """The caller's report, cached under the locale actually written (P7.3). 404 as above."""
    if await repo.determination_for_case(sm, determination_id, case_id) is None:
        raise ApiError(404, "not_found", "Not found")
    locale = served_locale(locale)
    cached = await repo.get_cached_report(sm, determination_id, locale)
    if cached is not None:
        return Report.model_validate(cached)
    rep = await deps.composer.compose(
        await context_for_case(sm, deps, determination_id, case_id), locale
    )
    await repo.put_cached_report(sm, determination_id, locale, rep.model_dump(mode="json"))
    return rep


@router.get("/{determination_id}", name="get_report")
async def get_report(
    determination_id: UUID,
    *,
    case_id: CaseDep,
    sm: SmDep,
    deps: DepsDep,
    response: Response,
    locale: Locale = "en",
) -> Report:
    rep = await report_for_case(sm, deps, determination_id, case_id, locale)
    response.headers["Cache-Control"] = "private, max-age=300"
    return rep
