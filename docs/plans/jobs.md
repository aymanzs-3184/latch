# jobs.md — `latch/jobs/`

**The pipeline and the worker.** Owns the stage machine that moves a document from
upload to report, the Postgres job queue, and the composition root (`wiring.py`).
It is the only place where all the sensors, the engine and the report meet — and it
meets them only through `latch.contracts.ports`.

Suggested bundle: A. Phase 1.

## Boundaries

- **You own:** `latch/jobs/**`, `latch/config/jobs.py`, `mk/jobs.mk`.
- **You read:** `latch.contracts`, `latch.config`, `latch.db.repo`, `latch.db.session`,
  every package's factory (via `wiring.py`), `latch.privacy.purge` (functions below).
- **You never touch:** any other package's internals. If a stage needs something a
  port doesn't offer, write a request file — don't reach into the package.
- `wiring.py` was written in Phase 0; after that it should never need to change
  (owners change what their factory returns, not the factory name).

## Files

```
latch/jobs/
  __init__.py
  __main__.py          `python -m latch.jobs` → run_worker()
  wiring.py            Deps + build_deps(settings)   (Phase 0, frozen)
  queue.py             enqueue / claim / heartbeat / checkpoint / finish / sweep  (SQL)
  logic.py             PURE helpers shared with evaluation: gate_fields(), build_timeline()
  pipeline.py          run_check(): the stage machine
  stages.py            one async function per stage
  errors.py            Transient / Permanent error classes + mapping table
  clock.py             assessment_date() — the ONE place that reads the clock
  runner.py            worker loop, concurrency, signals, sweeper, purge tick
  tests/
```

## Stage machine

```
             ┌────────────── transient error: requeue with backoff ─────────────┐
             ▼                                                                  │
queued ─▶ running: RENDER+REDACT ─▶ EXTRACT ─▶ GATE ─┬─▶ CLASSIFY ─▶ RULES ─▶ REPORT ─▶ DONE ─▶ succeeded
                                                     │
                                                     └─▶ needs_input  (student answers) ─▶ queued @ GATE
permanent error at any stage ─▶ failed (error_code)
```

Every stage is **idempotent** and **checkpointed**: after a stage's outputs are
persisted, `jobs.stage` advances. A crash resumes at the last checkpoint; re-running a
stage overwrites with identical data (upserts keyed by document/job).

| Stage | Reads | Does | Persists | Next |
|---|---|---|---|---|
| RENDER + REDACT (one step) | `raw/…` object | `text_layer.read` → `redactor.redact` → `redactor.paint` | painted PNGs to `derived/<doc>/page-<n>.png`; `document_pages` (redacted); `documents.sha256/page_count` | EXTRACT |
| EXTRACT | painted PNGs, redacted pages | `extractor.extract` | `extractions` row; audit `extraction` | GATE |
| GATE | extraction, `job.input.answers` | `with_answers`; compute `below(threshold)` ∪ required-not-null | — | CLASSIFY or **pause** |
| CLASSIFY | redacted pages | `segmenter.segment`; `classifier.classify` in a thread | `clause_store.save` | RULES |
| RULES | extraction, clauses/labels, timeline | `engine.determine(mode="production")` | `determination_store.save`; audit `determination` | REPORT |
| REPORT | determination etc. | `composer.compose(locale)` | `report_cache` row | DONE |

RENDER and REDACT are one step on purpose: the unredacted text layer exists only in
memory and is never persisted.

GATE details:
- `threshold = settings.extraction.confidence_threshold` (0.85).
- `REQUIRED_NON_NULL = {FieldName.AGREEMENT_DATE}` — the timeline cannot be built without
  it, so a confident "absent" still goes to the student.
- Pause = `status=needs_input, stage=GATE, locked_by=NULL`. Answers are written into
  `job.input["answers"]` by the API, which sets `status=queued, attempts=0`.
- `Timeline(agreement_date=facts["agreement_date"], assessment_date=job.input["assessment_date"],
  notice_date=…, bond_paid_date=…, increase_effective_date=…)` — the user dates come from
  `StartCheckRequest.timeline`.

`assessment_date` is computed **once**, when the check is created
(`clock.assessment_date(tz="Australia/Melbourne")`), and stored in `job.input`, so a
job resumed tomorrow is judged as of the day it started.

## `logic.py` — pure, shared with the evaluation harness

The harness runs the same ports in-process without the DB or queue. So that it can't
drift from production behaviour, the two decisions that aren't port calls live here as
pure functions, and both `stages.gate` and `latch/evaluation/runner.py` call them:

```python
REQUIRED_NON_NULL: Final = frozenset({FieldName.AGREEMENT_DATE})

def gate_fields(x: LeaseExtraction, threshold: float) -> list[FieldName]:
    """Fields the student must confirm (declaration order)."""
    below = set(x.below(threshold))
    below |= {n for n in REQUIRED_NON_NULL if x.fields[n].value is None and x.fields[n].source == "model"}
    return [n for n in FieldName if n in below]

def build_timeline(x: LeaseExtraction, threshold: float, t: TimelineInput,
                   assessment_date: date) -> Timeline:
    facts = x.facts(threshold)
    return Timeline(agreement_date=facts["agreement_date"], assessment_date=assessment_date,
                    notice_date=t.notice_date, bond_paid_date=t.bond_paid_date,
                    increase_effective_date=t.increase_effective_date,
                    bond_lodged_date=t.bond_lodged_date)
```

## `pipeline.py`

```python
@dataclass(frozen=True, slots=True)
class StageCtx:
    job: JobRecord            # dataclass snapshot of the row
    doc: DocumentRef
    deps: Deps
    sm: async_sessionmaker[AsyncSession]
    s: Settings
    worker_id: str

class Pause(Exception): ...           # raised by GATE; not an error

STAGES: Final[Mapping[Stage, Callable[[StageCtx], Awaitable[Stage]]]] = {
    Stage.RENDER: stages.render_and_redact,   # returns Stage.EXTRACT
    Stage.EXTRACT: stages.extract,
    Stage.GATE: stages.gate,
    Stage.CLASSIFY: stages.classify,
    Stage.RULES: stages.rules,
    Stage.REPORT: stages.report,
}

async def run_check(ctx: StageCtx) -> None:
    stage = ctx.job.stage
    while stage is not Stage.DONE:
        with tracer_span(stage):                 # timing per stage → logs/Sentry
            nxt = await STAGES[stage](ctx)
        if not await queue.checkpoint(ctx.sm, ctx.job.id, ctx.worker_id, nxt):
            raise LostLock(ctx.job.id)           # someone else owns it now; stop quietly
        stage = nxt
    await queue.succeed(ctx.sm, ctx.job.id, ctx.worker_id, determination_id=...)
```

Keep in-memory hand-offs out of `StageCtx`: each stage **reloads** what it needs
from the DB/object store. That costs a few ms and is what makes resumption correct.

## `queue.py` (raw SQL via `sqlalchemy.text`, all guarded by `locked_by`)

```sql
-- claim: one job, skip rows other workers hold
UPDATE jobs SET status='running', locked_by=:w, heartbeat_at=now(),
               attempts=attempts+1, updated_at=now()
WHERE id = (SELECT id FROM jobs
            WHERE status='queued' AND run_after <= now()
            ORDER BY run_after, created_at
            FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING *;

-- checkpoint (returns rowcount; 0 = lost the lock)
UPDATE jobs SET stage=:stage, heartbeat_at=now(), updated_at=now()
WHERE id=:id AND locked_by=:w AND status='running';

-- heartbeat, every settings.jobs.heartbeat_s while a job runs
UPDATE jobs SET heartbeat_at=now() WHERE id=:id AND locked_by=:w AND status='running';

-- pause / succeed / fail / retry: same guard, set locked_by=NULL
-- retry: status='queued', run_after = now() + (2 ^ attempts) * interval '5 seconds'

-- sweeper (every 30s): stale running jobs
UPDATE jobs SET status='queued', locked_by=NULL, run_after=now()
WHERE status='running' AND heartbeat_at < now() - make_interval(secs => :stale)
  AND attempts < :max RETURNING id;
UPDATE jobs SET status='failed', error_code='internal', locked_by=NULL
WHERE status='running' AND heartbeat_at < now() - make_interval(secs => :stale)
  AND attempts >= :max RETURNING id;
```

`enqueue_check(sm, document_id, req: StartCheckRequest, assessment_date) -> UUID` —
inserts `kind='check', status='queued', stage='render'`, then `NOTIFY latch_jobs`.

Optional wake-up: the runner holds one raw asyncpg connection with
`LISTEN latch_jobs` and wakes the claim loop on notification; `poll_interval_s` is the
fallback. Build polling first; add LISTEN only if latency matters.

## `errors.py`

```python
class Transient(Exception): ...     # retry with backoff
class Permanent(Exception):
    def __init__(self, code: str) -> None: self.code = code

ERROR_MAP: Final = {                # exception type name → (kind, error_code)
    "VlmUnavailable": ("transient", None),
    "OperationalError": ("transient", None),
    "UnreadableDocument": ("permanent", "unreadable_document"),
    "NotALease": ("permanent", "not_a_lease"),
    "CassetteMissing": ("permanent", "internal"),
}
```

Map by class **name** (string) so `jobs` doesn't import other packages' exception
modules. Unknown exceptions → transient until `max_attempts`, then `failed/internal`,
with the exception type (not message) in `error_detail` and the full trace to Sentry
with document text scrubbed (`before_send` drops `vars`/locals).

## `runner.py`

```python
async def run_worker(s: Settings, deps: Deps, *, stop: asyncio.Event) -> None:
    worker_id = f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(3)}"
    sem = asyncio.Semaphore(s.jobs.concurrency)
    async with asyncio.TaskGroup() as tg:
        tg.create_task(_sweeper(s, sm, stop))
        tg.create_task(_purge_tick(s, sm, deps.store, stop))      # hourly
        while not stop.is_set():
            await sem.acquire()
            job = await queue.claim(sm, worker_id)
            if job is None:
                sem.release()
                await _wait(stop, s.jobs.poll_interval_s)
                continue
            tg.create_task(_process(job, sem, ...))               # heartbeat task inside
```

- `_process` runs the handler for `job.kind`: `{"check": pipeline.run_check,
  "purge": purge_one}`; releases the semaphore in `finally`.
- Signals: SIGTERM/SIGINT set `stop`; stop claiming; wait ≤ 25 s for in-flight jobs;
  release unfinished ones (`status='queued', locked_by=NULL`). Fly `kill_timeout = 30`.
- `_purge_tick` calls `latch.privacy.purge.purge_due(s, sm, store) -> int` every hour.
  (Function signature fixed in Phase 0; privacy implements it.)
- CPU-bound classifier inference: `await anyio.to_thread.run_sync(deps.classifier.classify, clauses)`.
- Test helper (public, used by `tests/integration/`): `async def drain(s, deps, *, max_jobs=100) -> int`
  — claims and runs jobs until none are claimable, returns how many ran. No sweeper, no signals.

## Tests

All with the Phase 0 stubs or small fakes; DB tests use `clean_db`.

- `test_queue_claim_concurrency.py`: 50 queued jobs, 8 concurrent claimers → each job
  claimed exactly once.
- `test_queue_lost_lock.py`: checkpoint with the wrong worker id returns False.
- `test_sweeper.py`: set `heartbeat_at` in the past → requeued; at max attempts → failed.
- `test_pipeline_happy.py`: stubs end to end → `succeeded`, determination saved, report cached.
- `test_pipeline_gate.py`: fixture `extraction_needs_input.json` → `needs_input` at GATE;
  apply answers → resumes, never re-runs EXTRACT (assert fake extractor call count == 1).
- `test_pipeline_resume.py`: fake classifier raises once after CLASSIFY checkpoint of
  previous stage → job resumes at CLASSIFY on retry; outputs identical.
- `test_pipeline_errors.py`: `NotALease` → failed/`not_a_lease` on first attempt;
  `VlmUnavailable` → requeued with backoff.
- `test_no_unredacted_persisted.py`: fake text layer returns a page containing
  "John Citizen"; fake redactor replaces it; assert the string appears in no DB row
  and no object under `derived/`.
- `test_wiring_refuses_stubs_in_prod.py`.

## Tasks

- **J1** `queue.py` + queue tests.
- **J2** `stages.py` render/redact/extract/gate + gate tests.
- **J3** `stages.py` classify/rules/report + `pipeline.py` + resume tests.
- **J4** `errors.py`, `runner.py`, signals, sweeper, purge tick; `__main__.py`.
- **J5** Structured logging per stage (job id, stage, ms) and Sentry scrubbing.
- **J6** Latency budget test (`@pytest.mark.slow`): with replayed cassettes, p95 of the
  non-VLM stages < 10 s on a laptop for a 6-page lease.

## Done when

`make test-jobs` green, `make e2e-stub` green, and with real modules wired in
`make eval` runs the whole pipeline in-process through `pipeline.run_check`.
