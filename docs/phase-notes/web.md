# web — phase notes

## 2026-10-17 — IMPLEMENTATION_PHASES P0.1 and P0.2

**P0.1 — receipt date live.** `pnpm gen:api` against the committed `latch/api/openapi.json`
(contract 1.1.0) regenerated `src/lib/api/schema.d.ts` (adds `TimelineInput.bond_lodged_date`,
`ProblemDetail`, the 429 / 503 responses) and `src/lib/api/capabilities.ts`
(`supportsBondLodgedDate = true`). No type errors followed. The live build now enables the RTBA
receipt-date field and sends it: `tests/browser/live-build.spec.ts` was updated from "disabled"
to "enabled and sent as `bond_lodged_date`" and passes against a live (non-mock) build
(`LATCH_TEST_LIVE_BUILD=1`). README "Live integration" updated.

**P0.2 — every API error code has a message.** `src/lib/flow-messages.ts` `errors` now keys the
rate limit as `rate_limited` (what the API sends; the old `rate_limit` key never matched) and
adds `over_budget`, `no_case`, `unknown_field`, `invalid_request`, `not_ready` (mock only) and
`http_error`. `errorText` moved there from `AppFrame.tsx` (re-exported) so Node tests can import
it. `tests/error-codes.test.mjs` collects codes from three places and fails if any falls through
to "Something went wrong": the leading code of each non-2xx description in `openapi.json`
(FastAPI's "Validation Error" maps to `invalid_request`), the codes raised in `latch/api` and
`latch/jobs` (`ApiError(...)`, `problem(...)`, `too_many(code=...)`, `Permanent(...)`, the
`ERROR_MAP`), and the browser mocks. Seen to fail with the old map (`rate_limited`, `no_case`).

**P0.4 knock-on.** The contract fixtures gained Form 1 item 7 as `c0006`, so the cleaning-fee
clause is now `c0007`; `src/mocks/fixtures/report_en.json` was regenerated with
`scripts/generate-report-preview.py` (only `clause:c0006` → `clause:c0007` changed).

Checks run: `pnpm typecheck`, `pnpm lint`, `pnpm test` (22 tests), `pnpm build`, `pnpm e2e`
(15 passed, 1 skipped = the live spec, run separately). On this Windows machine Playwright's
bundled Chromium did not match the installed browsers, so e2e ran with
`PLAYWRIGHT_CHANNEL=msedge`; set `NEXT_TELEMETRY_DISABLED=1` as the README says.

Still open here: P11.2 (show `Retry-After`, friendly 503, disable "Check my lease" during a 429
back-off) — the messages exist now, the timing UI does not.

## 2026-10-18 — live stack runs end to end

- `next.config.ts`: `API_ORIGIN` defaults to `http://127.0.0.1:8000`. With `localhost`, Node
  (>= 17) tried `::1` first while uvicorn listens on IPv4 only, so every proxied `/api` call in
  `pnpm dev` failed with ECONNREFUSED and the page showed "Something went wrong".
- `scripts/live-smoke.mjs` (`make web-live-smoke FILE=...`): drives a real browser through the
  real stack (no mocks) — upload, timeline dates, confidence review if asked, report, delete —
  and fails on any page error or API 4xx/5xx. Verified with the clean PDF, the scan, the phone
  photo (the gate asked for the start date) and the not-a-lease PDF (clear error). Covers the
  manual half of P11.1; a CI version still needs the Docker runner.


## 2026-10-21 — display high, medium and low risk

- Updated from clean master 7135e30 to origin/master 3fa1235; implementation branch:
  web/risk-levels.
- ReportView now displays High risk / Medium risk / Low risk directly from each
  ReportItem.severity, with separate colours and explicit text. The existing outcome
  explanation and next actions remain visible. Preview and API reports share this view.
- No API, classifier, rule engine, contract or database changes are needed: the existing
  Severity enum already provides high / medium / low. Risk is not inferred from outcome.
- Fixed an existing next.config.ts ES module error: __dirname was undefined when the
  deployment tests imported the config. The tracing root now uses the project working
  directory (run Next commands from web/, as documented).
- Validation: typecheck and lint passed; 27 frontend unit tests passed; mock production
  build and 15 browser tests passed (3 live-only tests skipped); non-mock production
  build and 3 intercepted-API browser tests passed. Risk tests cover all three levels,
  independent outcomes, accessibility, and no horizontal overflow at 360px and 1280px.
  Use NEXT_TELEMETRY_DISABLED=1 on this Windows environment. Browser testing uses
  synthetic fixtures, not real leases or a running Python backend.
- Full Python make check / make e2e-stub were not run: make and uv are unavailable
  in this environment. This change is confined to the web UI and its handover note.

Reproduce from web/ (PowerShell):

    $env:NEXT_TELEMETRY_DISABLED = '1'
    pnpm typecheck
    pnpm lint
    pnpm test
    pnpm e2e
    $env:NEXT_PUBLIC_API_MOCKS = '0'
    $env:LATCH_TEST_LIVE_BUILD = '1'
    pnpm build
    pnpm exec playwright test tests/browser/live-build.spec.ts tests/browser/risk-levels.spec.ts


## 2026-10-21 — risk explanation and site audit

- Re-fetched origin; master remains 3fa1235. No user changes were present.
- Rewrote risk presentation: a shared "How to read risk levels" guide explains each
  level and states it concerns one flagged item, not a whole lease or probability of
  unlawfulness. Each card now separates its severity from its rule-check/review status.
  Review copy explicitly says a breach has not been confirmed. No model, rule pack,
  contract, outcome or backend ordering was changed.
- Reproduced missing/unknown severity as blank badges in a production browser test
  before fixing it. Unsupported values now render neutral "Risk unavailable" badges,
  never default low. Empty reports get no invented risk rating or unused guide.
- Frontend: typecheck, lint, generated API/fixture sync (no drift), and 29 unit tests
  passed. Mock production build + 15 browser tests passed; non-mock production build
  + 5 intercepted-API tests passed. The two builds skip each other's tests as intended.
  Screenshots and axe checks passed at 360px/1280px; preview also passed at 390px.
- Expanded backend offline audit: 877 passed, 23 skipped, 59 deselected across contracts,
  rules, report, classifier, API, jobs, extraction, privacy, config and architecture,
  excluding tests/architecture/test_alembic_config.py (known reproduced failure below).
  Ruff checks and format checks of the four risk-related packages passed (99 files).
- Separate existing Windows issue: three Alembic architecture tests fail because
  alembic.ini contains a UTF-8 em dash while Alembic explicitly reads encoding=locale
  (cp936 here). PYTHONUTF8=1 does not override that explicit locale encoding. Request:
  docs/requests/2026-10-21-web-to-db-alembic-windows-encoding.md. Shared config untouched.
- Backend tests use the locked dependency versions in a new gitignored .venv. Added
  the locked sklearn/scipy/joblib/threadpoolctl versions for classifier baseline tests.
  Set TEMP/TMP to a dedicated writable directory for pytest's Windows temp permissions.
  uv used --no-cache and --link-mode copy to avoid local cross-drive cache errors.
- Started the verified mock production website at http://localhost:3000/ for the user.
  A browser tested synthetic-PDF upload -> report and /preview on that exact address,
  with no page errors. This is explicitly demo mode: no running database/object store/API
  or Docker executable was available; no live model call, real-stack e2e-stub or model
  accuracy claim is made. A live backend remains necessary to test actual lease analysis.

## 2026-10-21 — D32 lease facts (synthetic-lease evaluation step 3)
- Review screen: `duration` fields (text, "6 months"), enum options per field (bond_lodgement),
  labels for the ten new fields; `canonicalDuration` mirrors contracts + tests. `schema.d.ts`
  regenerated. After merging master (risk levels, `next.config.ts` fix): typecheck, lint and all
  31 `pnpm test` cases pass.
