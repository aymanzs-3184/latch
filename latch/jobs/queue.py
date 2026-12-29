"""Postgres job queue. Raw SQL via sqlalchemy.text; every write is guarded by locked_by.

Claiming uses FOR UPDATE SKIP LOCKED so concurrent workers never take the same job.
"""

import json
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.contracts import JobStatus, Stage, StartCheckRequest
from latch.db.session import transaction

SM = async_sessionmaker[AsyncSession]


@dataclass(frozen=True, slots=True)
class JobRecord:
    """Snapshot of a jobs row."""

    id: UUID
    document_id: UUID
    kind: str
    status: JobStatus
    stage: Stage
    attempts: int
    input: dict[str, Any]
    determination_id: UUID | None
    locked_by: str | None
    error_code: str | None

    @classmethod
    def from_row(cls, r: RowMapping) -> "JobRecord":
        return cls(
            id=r["id"],
            document_id=r["document_id"],
            kind=r["kind"],
            status=JobStatus(r["status"]),
            stage=Stage(r["stage"]),
            attempts=r["attempts"],
            input=r["input"],
            determination_id=r["determination_id"],
            locked_by=r["locked_by"],
            error_code=r["error_code"],
        )


async def _one(sm: SM, sql: str, **params: object) -> JobRecord | None:
    async with transaction(sm) as s:
        row = (await s.execute(text(sql), params)).mappings().first()
    return None if row is None else JobRecord.from_row(row)


async def _count(sm: SM, sql: str, **params: object) -> int:
    async with transaction(sm) as s:
        return (await s.execute(text(sql), params)).rowcount  # type: ignore[attr-defined, no-any-return]


# --- producers ---------------------------------------------------------------------------


async def enqueue_check(
    sm: SM, document_id: UUID, req: StartCheckRequest, assessment_date: date
) -> UUID:
    """Queue a check at RENDER. assessment_date is fixed here, so a job resumed tomorrow is
    judged as of the day it started."""
    job_id = uuid4()
    payload = {
        "timeline": req.timeline.model_dump(mode="json"),
        "locale": req.locale,
        "assessment_date": assessment_date.isoformat(),
    }
    async with transaction(sm) as s:
        await s.execute(
            text(
                "INSERT INTO jobs (id, document_id, kind, status, stage, attempts, input) "
                "VALUES (:id, :doc, 'check', 'queued', 'render', 0, CAST(:input AS jsonb))"
            ),
            {"id": job_id, "doc": document_id, "input": json.dumps(payload)},
        )
        await s.execute(text("NOTIFY latch_jobs"))
    return job_id


async def submit_answers(sm: SM, job_id: UUID, answers: dict[str, str | None]) -> bool:
    """Merge answers into input.answers and re-queue at GATE. False unless needs_input."""
    n = await _count(
        sm,
        "UPDATE jobs SET input = jsonb_set(input, '{answers}', "
        "  COALESCE(input->'answers', '{}'::jsonb) || CAST(:answers AS jsonb)), "
        "  status='queued', stage='gate', attempts=0, run_after=now(), updated_at=now() "
        "WHERE id=:id AND status='needs_input'",
        id=job_id,
        answers=json.dumps(answers),
    )
    if n:
        async with transaction(sm) as s:
            await s.execute(text("NOTIFY latch_jobs"))
    return n == 1


async def get_job(sm: SM, job_id: UUID) -> JobRecord | None:
    return await _one(sm, "SELECT * FROM jobs WHERE id=:id", id=job_id)


# --- worker ------------------------------------------------------------------------------


async def claim(sm: SM, worker_id: str) -> JobRecord | None:
    """Claim one runnable job, skipping rows other workers hold."""
    return await _one(
        sm,
        "UPDATE jobs SET status='running', locked_by=:w, heartbeat_at=now(), "
        "  attempts=attempts+1, updated_at=now() "
        "WHERE id = (SELECT id FROM jobs "
        "            WHERE status='queued' AND run_after <= now() "
        "            ORDER BY run_after, created_at "
        "            FOR UPDATE SKIP LOCKED LIMIT 1) "
        "RETURNING *",
        w=worker_id,
    )


_GUARD = "WHERE id=:id AND locked_by=:w AND status='running'"


async def checkpoint(sm: SM, job_id: UUID, worker_id: str, stage: Stage) -> bool:
    """Advance the stage. False = lost the lock."""
    return (
        await _count(
            sm,
            f"UPDATE jobs SET stage=:stage, heartbeat_at=now(), updated_at=now() {_GUARD}",
            id=job_id,
            w=worker_id,
            stage=stage.value,
        )
        == 1
    )


async def heartbeat(sm: SM, job_id: UUID, worker_id: str) -> bool:
    return (
        await _count(sm, f"UPDATE jobs SET heartbeat_at=now() {_GUARD}", id=job_id, w=worker_id)
        == 1
    )


async def set_determination(sm: SM, job_id: UUID, worker_id: str, determination_id: UUID) -> bool:
    return (
        await _count(
            sm,
            f"UPDATE jobs SET determination_id=:d, updated_at=now() {_GUARD}",
            id=job_id,
            w=worker_id,
            d=determination_id,
        )
        == 1
    )


async def pause(sm: SM, job_id: UUID, worker_id: str) -> bool:
    """Wait for the student: needs_input at GATE, lock released."""
    return (
        await _count(
            sm,
            "UPDATE jobs SET status='needs_input', stage='gate', locked_by=NULL, "
            f"  updated_at=now() {_GUARD}",
            id=job_id,
            w=worker_id,
        )
        == 1
    )


async def succeed(sm: SM, job_id: UUID, worker_id: str) -> bool:
    return (
        await _count(
            sm,
            "UPDATE jobs SET status='succeeded', stage='done', locked_by=NULL, "
            f"  updated_at=now() {_GUARD}",
            id=job_id,
            w=worker_id,
        )
        == 1
    )


async def fail(sm: SM, job_id: UUID, worker_id: str, code: str, detail: str | None = None) -> bool:
    """detail is an exception TYPE name, never a message (messages can hold document text)."""
    return (
        await _count(
            sm,
            "UPDATE jobs SET status='failed', error_code=:code, error_detail=:detail, "
            f"  locked_by=NULL, updated_at=now() {_GUARD}",
            id=job_id,
            w=worker_id,
            code=code,
            detail=detail,
        )
        == 1
    )


async def retry(sm: SM, job_id: UUID, worker_id: str) -> bool:
    """Re-queue with exponential backoff: 2^attempts x 5 s."""
    return (
        await _count(
            sm,
            "UPDATE jobs SET status='queued', locked_by=NULL, updated_at=now(), "
            "  run_after = now() + power(2, attempts) * interval '5 seconds' "
            f"{_GUARD}",
            id=job_id,
            w=worker_id,
        )
        == 1
    )


async def release(sm: SM, job_id: UUID, worker_id: str) -> bool:
    """Give an unfinished job back on shutdown (no backoff, attempt not counted)."""
    return (
        await _count(
            sm,
            "UPDATE jobs SET status='queued', locked_by=NULL, attempts=GREATEST(attempts-1, 0), "
            f"  run_after=now(), updated_at=now() {_GUARD}",
            id=job_id,
            w=worker_id,
        )
        == 1
    )


async def sweep(sm: SM, stale_after_s: float, max_attempts: int) -> tuple[int, int]:
    """Requeue (or fail, at max attempts) running jobs whose heartbeat went stale.

    Returns (requeued, failed).
    """
    stale = "status='running' AND heartbeat_at < now() - make_interval(secs => :stale)"
    requeued = await _count(
        sm,
        f"UPDATE jobs SET status='queued', locked_by=NULL, run_after=now(), updated_at=now() "
        f"WHERE {stale} AND attempts < :max",
        stale=stale_after_s,
        max=max_attempts,
    )
    failed = await _count(
        sm,
        f"UPDATE jobs SET status='failed', error_code='internal', locked_by=NULL, "
        f"  updated_at=now() WHERE {stale} AND attempts >= :max",
        stale=stale_after_s,
        max=max_attempts,
    )
    return requeued, failed
