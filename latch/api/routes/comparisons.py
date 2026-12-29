"""GET /v1/comparisons/risk — how an updated lease's check moves its old version's check.

Both determinations come from ordinary lease checks in the caller's case. The comparison is
composed from their reports and engine output; it is never stored.
"""

from typing import Annotated
from uuid import UUID

import anyio
from fastapi import APIRouter, Query, Request, Response

from latch.comparison.risk import CheckedLease, clause_similarities, compare_risk
from latch.comparison.schema import RiskComparison
from latch.comparison.semantic import LocalEmbedder

from ..deps import CaseDep, DepsDep, SmDep
from .reports import context_for_case, report_for_case

router = APIRouter(prefix="/v1/comparisons", tags=["comparisons"])


@router.get("/risk", name="compare_risk")
async def get_risk_comparison(
    old: Annotated[UUID, Query(description="determination_id of the old lease's check")],
    new: Annotated[UUID, Query(description="determination_id of the updated lease's check")],
    *,
    case_id: CaseDep,
    sm: SmDep,
    deps: DepsDep,
    request: Request,
    response: Response,
) -> RiskComparison:
    """404 unless both checks are in the caller's case (never 403)."""
    leases = []
    for determination_id in (old, new):
        report = await report_for_case(sm, deps, determination_id, case_id)
        ctx = await context_for_case(sm, deps, determination_id, case_id)
        leases.append(CheckedLease(report, ctx.determination, ctx.clauses))
    service = getattr(request.app.state, "comparison_service", None)
    embedder = service.embedder if service is not None else None
    if embedder is None:
        embedder = getattr(request.app.state, "comparison_embedder", None)
        if embedder is None:
            embedder = request.app.state.comparison_embedder = LocalEmbedder()
    similarities = await anyio.to_thread.run_sync(
        clause_similarities,
        embedder.encode,
        [c.text for c in leases[0].clauses],
        [c.text for c in leases[1].clauses],
    )
    response.headers["Cache-Control"] = "no-store"
    return compare_risk(leases[0], leases[1], similarities)
