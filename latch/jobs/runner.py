"""Worker loop: claim -> run -> finish, plus the stale-job sweeper and hourly purge tick.

`drain()` is the public test helper used by tests/integration: it runs jobs until none are
claimable, without the sweeper or signal handling.
"""

import asyncio
import contextlib
import logging
import os
import secrets
import socket
from typing import Final

import sentry_sdk
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.config import Settings
from latch.db.session import make_sessionmaker
from latch.privacy.purge import purge_due

from . import errors, pipeline, queue
from .queue import JobRecord
from .wiring import Deps

log = logging.getLogger(__name__)

SWEEP_EVERY_S: Final = 30.0
PURGE_EVERY_S: Final = 3600.0
SHUTDOWN_GRACE_S: Final = 25.0


def new_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(3)}"


async def _heartbeat(
    sm: async_sessionmaker[AsyncSession], job: JobRecord, worker_id: str, every_s: float
) -> None:
    while True:
        await asyncio.sleep(every_s)
        if not await queue.heartbeat(sm, job.id, worker_id):
            return


async def process(
    job: JobRecord,
    s: Settings,
    deps: Deps,
    sm: async_sessionmaker[AsyncSession],
    worker_id: str,
) -> None:
    """Run one claimed job to a terminal state (or pause / retry). Never raises."""
    # Own Sentry scope per job: jobs run concurrently, so tags must not leak between them.
    with sentry_sdk.isolation_scope() as scope:
        scope.set_tag("job_id", str(job.id))
        await _process(job, s, deps, sm, worker_id)


async def _process(
    job: JobRecord,
    s: Settings,
    deps: Deps,
    sm: async_sessionmaker[AsyncSession],
    worker_id: str,
) -> None:
    hb = asyncio.create_task(_heartbeat(sm, job, worker_id, s.jobs.heartbeat_s))
    try:
        if job.kind != "check":
            raise errors.Permanent("internal")
        ctx = await pipeline.build_ctx(job, deps, sm, s, worker_id)
        await pipeline.run_check(ctx)
    except errors.LostLock:
        log.warning("lost lock", extra={"job_id": str(job.id)})
    except Exception as e:
        kind, code = errors.classify(e)
        extra = {"job_id": str(job.id), "error": type(e).__name__, "kind": kind}
        if kind == "transient" and job.attempts < s.jobs.max_attempts:
            log.warning("job failed, retrying", extra=extra)
            await queue.retry(sm, job.id, worker_id)
        else:
            # exc_info sends the trace to Sentry; observability drops the message, which
            # could hold document text
            log.error("job failed", extra=extra, exc_info=e)
            await queue.fail(sm, job.id, worker_id, code or "internal", type(e).__name__)
    finally:
        hb.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await hb


async def drain(s: Settings, deps: Deps, *, max_jobs: int = 100) -> int:
    """Claim and run jobs until none are claimable. Returns how many ran."""
    sm = make_sessionmaker(s)
    worker_id = new_worker_id()
    ran = 0
    while ran < max_jobs:
        job = await queue.claim(sm, worker_id)
        if job is None:
            break
        await process(job, s, deps, sm, worker_id)
        ran += 1
    return ran


async def _wait(stop: asyncio.Event, seconds: float) -> None:
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), timeout=seconds)


async def _sweeper(s: Settings, sm: async_sessionmaker[AsyncSession], stop: asyncio.Event) -> None:
    while not stop.is_set():
        requeued, failed = await queue.sweep(sm, s.jobs.stale_after_s, s.jobs.max_attempts)
        if requeued or failed:
            log.warning("swept stale jobs", extra={"requeued": requeued, "failed": failed})
        await _wait(stop, SWEEP_EVERY_S)


async def _purge_tick(
    s: Settings, sm: async_sessionmaker[AsyncSession], deps: Deps, stop: asyncio.Event
) -> None:
    while not stop.is_set():
        n = await purge_due(s, sm, deps.store)
        if n:
            log.info("purged documents", extra={"count": n})
        await _wait(stop, PURGE_EVERY_S)


async def run_worker(s: Settings, deps: Deps, *, stop: asyncio.Event) -> None:
    """Poll for jobs until `stop` is set; then finish in-flight jobs (bounded grace)."""
    sm = make_sessionmaker(s)
    worker_id = new_worker_id()
    sem = asyncio.Semaphore(s.jobs.concurrency)
    inflight: set[asyncio.Task[None]] = set()
    background = [
        asyncio.create_task(_sweeper(s, sm, stop)),
        asyncio.create_task(_purge_tick(s, sm, deps, stop)),
    ]
    log.info("worker started", extra={"worker_id": worker_id})
    try:
        while not stop.is_set():
            await sem.acquire()
            job = await queue.claim(sm, worker_id)
            if job is None:
                sem.release()
                await _wait(stop, s.jobs.poll_interval_s)
                continue

            async def _run(j: JobRecord = job) -> None:
                try:
                    await process(j, s, deps, sm, worker_id)
                finally:
                    sem.release()

            t = asyncio.create_task(_run())
            inflight.add(t)
            t.add_done_callback(inflight.discard)
    finally:
        if inflight:
            _, pending = await asyncio.wait(inflight, timeout=SHUTDOWN_GRACE_S)
            for t in pending:
                t.cancel()
        for t in background:
            t.cancel()
        await asyncio.gather(*background, return_exceptions=True)
        log.info("worker stopped", extra={"worker_id": worker_id})
