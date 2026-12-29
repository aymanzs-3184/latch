"""The Postgres queue: claiming under concurrency, the lock guard, and the stale-job sweeper.

Covers the plan's test_queue_claim_concurrency, test_queue_lost_lock and test_sweeper.
"""

import asyncio
from uuid import UUID

import pytest
from sqlalchemy import text

from latch.contracts import JobStatus, Stage
from latch.db.session import transaction
from latch.jobs import queue

from .helpers import SM, MemoryStore, job_row, queue_check

pytestmark = pytest.mark.db


async def test_each_job_claimed_exactly_once_by_concurrent_workers(clean_db: SM, store):
    jobs = {await queue_check(clean_db, store) for _ in range(50)}

    async def worker(n: int) -> list[UUID]:
        got = []
        while (job := await queue.claim(clean_db, f"w{n}")) is not None:
            got.append(job.id)
        return got

    claimed = [j for batch in await asyncio.gather(*(worker(n) for n in range(8))) for j in batch]
    assert len(claimed) == len(set(claimed)) == 50
    assert set(claimed) == jobs


async def test_claim_marks_running_and_counts_the_attempt(clean_db: SM, store):
    job_id = await queue_check(clean_db, store)
    job = await queue.claim(clean_db, "w1")
    assert job is not None and job.id == job_id
    assert (job.status, job.locked_by, job.attempts) == (JobStatus.RUNNING, "w1", 1)
    assert await queue.claim(clean_db, "w2") is None  # nothing else is queued


async def test_lost_lock_every_write_is_guarded(clean_db: SM, store):
    job_id = await queue_check(clean_db, store)
    await queue.claim(clean_db, "owner")

    assert not await queue.checkpoint(clean_db, job_id, "intruder", Stage.EXTRACT)
    assert not await queue.heartbeat(clean_db, job_id, "intruder")
    assert not await queue.succeed(clean_db, job_id, "intruder")
    assert not await queue.fail(clean_db, job_id, "intruder", "internal")
    assert (await job_row(clean_db, job_id)).stage is Stage.RENDER  # untouched

    assert await queue.checkpoint(clean_db, job_id, "owner", Stage.EXTRACT)
    assert (await job_row(clean_db, job_id)).stage is Stage.EXTRACT


async def _go_stale(sm: SM, job_id) -> None:
    async with transaction(sm) as s:
        await s.execute(
            text("UPDATE jobs SET heartbeat_at = now() - interval '1 hour' WHERE id = :id"),
            {"id": job_id},
        )


async def test_sweeper_requeues_a_stale_job(clean_db: SM, store):
    job_id = await queue_check(clean_db, store)
    await queue.claim(clean_db, "crashed")
    await _go_stale(clean_db, job_id)

    assert await queue.sweep(clean_db, stale_after_s=60, max_attempts=3) == (1, 0)
    job = await job_row(clean_db, job_id)
    assert (job.status, job.locked_by) == (JobStatus.QUEUED, None)


async def test_sweeper_leaves_fresh_jobs_alone(clean_db: SM, store):
    await queue_check(clean_db, store)
    await queue.claim(clean_db, "alive")
    assert await queue.sweep(clean_db, stale_after_s=60, max_attempts=3) == (0, 0)


async def test_sweeper_fails_a_stale_job_at_max_attempts(clean_db: SM, store):
    job_id = await queue_check(clean_db, store)
    for _ in range(3):  # three crashed attempts
        await queue.claim(clean_db, "crashed")
        await _go_stale(clean_db, job_id)
        await queue.sweep(clean_db, stale_after_s=60, max_attempts=3)

    job = await job_row(clean_db, job_id)
    assert (job.status, job.error_code, job.attempts) == (JobStatus.FAILED, "internal", 3)


async def test_submit_answers_only_when_waiting(clean_db: SM, store: MemoryStore):
    job_id = await queue_check(clean_db, store)
    assert not await queue.submit_answers(clean_db, job_id, {"bond_amount": "3500.00"})
    await queue.claim(clean_db, "w1")
    assert await queue.pause(clean_db, job_id, "w1")

    assert await queue.submit_answers(clean_db, job_id, {"bond_amount": "3500.00"})
    job = await job_row(clean_db, job_id)
    assert (job.status, job.stage, job.attempts) == (JobStatus.QUEUED, Stage.GATE, 0)
    assert job.input["answers"] == {"bond_amount": "3500.00"}
