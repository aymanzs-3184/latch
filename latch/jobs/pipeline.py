"""run_check(): the stage machine.

queued -> RENDER+REDACT -> EXTRACT -> GATE -> CLASSIFY -> RULES -> REPORT -> DONE -> succeeded
GATE may pause the job (needs_input) until the student answers.

Each stage is idempotent and checkpointed; each stage RELOADS what it needs from the DB /
object store, which is what makes resumption after a crash correct.
"""

import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Final

import sentry_sdk
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.config import Settings
from latch.contracts import DocumentRef, Stage
from latch.db import repo
from latch.db.models import DocumentStatus

from . import queue, stages
from .errors import LostLock, Permanent
from .queue import JobRecord
from .wiring import Deps

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class StageCtx:
    job: JobRecord  # snapshot of the row when the job was claimed
    doc: DocumentRef
    deps: Deps
    sm: async_sessionmaker[AsyncSession]
    s: Settings
    worker_id: str


StageFn = Callable[[StageCtx], Awaitable[Stage]]

STAGES: Final[Mapping[Stage, StageFn]] = {
    Stage.RENDER: stages.render_and_redact,  # returns Stage.EXTRACT
    Stage.REDACT: stages.render_and_redact,  # never checkpointed; same step as RENDER
    Stage.EXTRACT: stages.extract,
    Stage.GATE: stages.gate,
    Stage.CLASSIFY: stages.classify,
    Stage.RULES: stages.rules,
    Stage.REPORT: stages.report,
}


async def build_ctx(
    job: JobRecord, deps: Deps, sm: async_sessionmaker[AsyncSession], s: Settings, worker: str
) -> StageCtx:
    doc = await repo.get_document(sm, job.document_id)
    if doc is None:
        raise Permanent("internal")
    ref = DocumentRef(
        document_id=doc.id,
        case_id=doc.case_id,
        raw_key=doc.raw_key,
        content_type=doc.content_type,
        sha256=doc.sha256,
        page_count=doc.page_count,
    )
    return StageCtx(job=job, doc=ref, deps=deps, sm=sm, s=s, worker_id=worker)


def _timing(ctx: StageCtx, stage: Stage, t0: float) -> dict[str, str | int]:
    """The fields every stage log line carries: job id, stage, elapsed ms."""
    ms = round((time.perf_counter() - t0) * 1000)
    return {"job_id": str(ctx.job.id), "stage": stage.value, "ms": ms}


async def run_check(ctx: StageCtx) -> None:
    """Run from the job's current stage to DONE (or pause at GATE)."""
    stage = ctx.job.stage
    while stage is not Stage.DONE:
        sentry_sdk.set_tag("stage", stage.value)  # so an error event says where it happened
        t0 = time.perf_counter()
        try:
            nxt = await STAGES[stage](ctx)
        except stages.Pause:
            if not await queue.pause(ctx.sm, ctx.job.id, ctx.worker_id):
                raise LostLock(ctx.job.id) from None
            log.info("job paused", extra=_timing(ctx, stage, t0))
            return
        except Exception as e:
            # the runner decides retry vs fail; this records which stage and how long
            log.warning(
                "stage failed", extra={**_timing(ctx, stage, t0), "error": type(e).__name__}
            )
            raise
        log.info("stage done", extra=_timing(ctx, stage, t0))
        if not await queue.checkpoint(ctx.sm, ctx.job.id, ctx.worker_id, nxt):
            raise LostLock(ctx.job.id)  # someone else owns it now; stop quietly
        stage = nxt
    await repo.set_document_meta(ctx.sm, ctx.doc.document_id, status=DocumentStatus.PROCESSED)
    if not await queue.succeed(ctx.sm, ctx.job.id, ctx.worker_id):
        raise LostLock(ctx.job.id)
