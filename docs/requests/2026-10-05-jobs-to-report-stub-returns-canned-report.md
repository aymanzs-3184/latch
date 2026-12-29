# Request: report stub ignores the determination (jobs → report)

**From:** jobs (bundle A) · **To:** report (bundle C) · **Date:** 2026-10-05 · **Priority:** high before any demo

## What we need
`build_composer` returns the Phase 0 stub, which returns `latch/contracts/fixtures/report_en.json`
verbatim whatever the engine decided. Until the real composer lands, please make the stub
say so, or build the report from `ReportContext.determination`.

## Why
Live run on 2026-10-05 (sample lease, real extraction, real rule pack): the determination
had **zero flags** (every rule is still disabled), but the report said *"We found 1 issue
and 1 clause worth asking about"*, a bond breach of $3,500 vs $2,686.67, and a cleaning-fee
clause. It looks correct by coincidence (the fixture matches the sample lease). Any other
lease, e.g. `latch/extraction/tests/fixtures/lease_weekly_3page.pdf`, gets the same text.

## Suggested change (any one)
- Stub sets `verdict`/`headline` to a clear placeholder ("report not built yet") and lists
  `determination.results` outcomes as items; or
- ship the real `compose()` for the rule message keys first, clauses later.

## Meanwhile
jobs keeps calling `composer.compose(ctx, locale)` unchanged. Nobody should demo the report
text until this is fixed.

## Resolved (2026-10-17)
`build_composer` returns the real deterministic `Composer` (`latch/report/compose.py`, `IS_STUB = False`), which builds the report from `ReportContext.determination` and the rule message keys in `latch/report/locales/en.yaml`. The canned fixture is no longer returned for live cases.
