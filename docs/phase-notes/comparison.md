# 2026-10-22 — temporary old/new lease comparison

Base: `master` / `c28ab4c`; branch: `comparison/lease-diff`. The team discussion scoped
the first release to two explicit uploads on a separate Compare page. Accounts, history,
automatic version dating and charging are not part of this implementation.

## Delivered

- `/compare` with explicit old/updated file pickers, English labels, single-file selection,
  accessible navigation, cancellation, clear/reset, summaries and mobile/desktop layouts.
- `POST /v1/comparisons`, also included in the normal API/OpenAPI. Frozen feature-specific
  models live in `latch/comparison/schema.py`; existing core contracts are unchanged.
- Reuses the latest real extraction reader and improved clause segmenter. Local MiniLM
  semantic matching pairs candidate clauses; exact text diff retains amounts, dates,
  negation and punctuation. Reordering, uncertain matches, duplicate clauses and full
  extracted text outside recognised clauses are handled explicitly. No legal outcomes.
- No database, account, cookie, job, paid model API or stored document history. Streamed
  request bounds, decoded file/text/section limits, single-running-comparison guard,
  rate limiting and no-store responses. Public pinned weights are the only persistent cache.
- An optional standalone API at port 8765 allows local work without the full stack.
  `COMPARISON_API_ORIGIN` redirects only comparison requests; existing API routes keep their
  original origin. Mock mode deliberately disables comparison instead of faking results.
- No shared settings, dependencies/lockfiles, database schemas, migrations, legal rules or
  policy thresholds changed. API and TypeScript snapshots were regenerated, not hand-edited.

## Validation

- Comparison package: **32 passed**, including real synthetic PDFs, lossless amount/date/
  negation differences, reordering/duplicates, ambiguity, preamble changes, invalid/oversized
  requests, no login/DB/cookie, busy/missing-model behaviour, Word converter integration
  (substituted converter), OCR warnings and the actual pinned model with sockets disabled.
- Related Python regression: **339 passed, 4 skipped, 31 deselected** across comparison,
  API, extraction, contracts and architecture. Used `python -X utf8` for this Windows host.
  DB/network tests were excluded; the three already-known Windows Alembic locale tests in
  `tests/architecture/test_alembic_config.py` were also excluded. No full `make check` or
  database-backed `e2e-stub` pass is claimed.
- Ruff check/format and strict mypy on the feature/API entrypoint passed. Import-linter:
  **3 kept, 0 broken**. Generated API snapshots are current; `git diff --check` passed.
- Frontend: typecheck, lint, **33 unit tests**, production live and mock builds passed.
- Edge browser: **8 live-build tests passed**, including 3 actual comparison tests through
  HTTP/local model and 5 existing upload/report/risk tests using intercepted API fixtures.
  **15 mock-build browser tests passed** (8 live-only tests intentionally skipped).
- Comparison screenshots at 390px and 1280px inspected; axe checks and no horizontal overflow
  passed, including after showing unchanged clauses and opening full-text differences.
  Clearing removes selected files and results; browser local/session storage remains empty.

## Limits and handover

PDF comparison was tested end to end. Real Word conversion and image OCR still require the
existing Gotenberg/Tesseract services and were not tested with those live services here.
Unrecognised pages fail visibly; ambiguous split/merge alignments remain additions/removals.
Similarity cutoffs are conservative heuristics, not calibrated accuracy or legal confidence.

The standalone service uses port 8765 because Windows rejected a bind on 8000 on this host.
No existing process was terminated. Only test services started in this work were restarted.
Run/setup instructions, model attribution, limits and privacy details are in
`latch/comparison/README.md`. No `.env`, real lease, model weight or private fixture was committed
or uploaded. Source changes remain local and uncommitted for review.

## 2026-10-22 (later) — lease check of both versions and the risk change (D34)

- `latch/comparison/risk.py` (pure) + `schema.py` (`RiskComparison`, `RiskChange`,
  `SeverityCounts`); `latch/api/routes/comparisons.py` serves `GET /v1/comparisons/risk`;
  `reports.py` now exposes `report_for_case` / `context_for_case` (same caching as before).
- Web: `CompareChecks` (progress, inline review, risk summary, updated lease's full report,
  old report collapsed, delete both), `ReviewForm` extracted from `/review`,
  `lib/compare-checks.ts` (sequential start in one case, cleanup on failure/cancel),
  copy helpers in `lib/comparison.ts`. `ReportView` takes an optional `label` so two reports on
  one page keep unique region names (axe).
- Tests: `test_risk.py` (13), `latch/api/tests/test_comparisons.py` (3, Postgres),
  `compare-risk.spec.ts` (4, intercepted API, 390/1280 px, axe), web unit test; the existing
  live text-comparison spec now unticks the lease check so it never starts paid checks.
