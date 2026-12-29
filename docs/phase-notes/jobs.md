# Phase notes — jobs

## J5: structured logging + Sentry (`observability.py`)

- `setup(settings)` = JSON logs on stderr + Sentry when `LATCH_CORE__SENTRY_DSN` is set.
  Called by `python -m latch.jobs` and by the API's lifespan (`latch/api/main.py`).
- One JSON object per line: `ts`, `level`, `logger`, `msg`, plus every `extra=` key.
  Exceptions go out as `exc_type` + `stack` (frames only): the message can quote document
  text (pydantic errors do).
- Every stage logs `stage done` / `stage failed` / `job paused` with `job_id`, `stage`, `ms`.
- Sentry: `before_send=scrub_event` replaces exception messages, drops frame vars,
  log params, request body/cookies/headers/query, and breadcrumb URL query strings
  (presigned URLs). Each job runs in its own isolation scope tagged `job_id` + `stage`.
  No tracing (`traces_sample_rate` unset): stage timings live in the logs.

## J6: latency budget (`tests/test_latency.py`, `db` + `slow`)

10 runs of a generated 6-page lease through `drain()`: real text layer, real segmenter,
real rule pack, stub extractor in place of cassettes (the VLM stage is excluded from the
budget anyway). On Tom's laptop 2026-10-05: non-VLM p95 ≈ 1.5 s against the 10 s budget.

## Tests (the plan's list)

All in `latch/jobs/tests/`; DB tests need Postgres only (`helpers.MemoryStore` stands in
for MinIO; tests/integration covers the real store).

| plan name | where |
|---|---|
| test_queue_claim_concurrency, test_queue_lost_lock, test_sweeper | `test_queue.py` |
| test_pipeline_happy / gate / resume / errors | `test_pipeline.py` |
| test_no_unredacted_persisted, test_wiring_refuses_stubs_in_prod | `test_privacy_and_wiring.py` |

Mutation-checked 2026-10-05: saving the unredacted pages, or a GATE that never pauses,
each fails a test. Note: the `settings` fixture (latch.testing.db) reads the developer's
`.env`, so tests must not assume a mode a `.env` can override.

## 2026-10-21 — D32 lease facts (synthetic-lease evaluation step 3)
- `build_timeline` fills notice/increase/bond dates from gated extracted facts when the student
  gave none; the student's date always wins.
