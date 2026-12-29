# Phase notes — api

## A6: rate limits (`ratelimit.py`), 2026-10-05

| limit | where | setting (`ApiSettings`) | response |
|---|---|---|---|
| new documents per client IP | in-memory token bucket, `create_document` route dependency | `rate_limit_documents_per_hour` = 20 | 429 `rate_limited` + `Retry-After` |
| checks per case, rolling 1 h | SQL over `jobs` | `rate_limit_checks_per_hour` = 10 | 429 `rate_limited` + `Retry-After` (when the oldest check ages out) |
| checks for everyone, rolling 24 h | SQL over `jobs` | `daily_check_budget` = 500 | 503 `over_budget` |

- The IP limit runs as a route dependency, so a refused request creates no case/cookie.
  Clearing the cookie to get a new case doesn't get round it.
- Check limits run after the upload guards and before `enqueue_check`: a refused check
  queues nothing. Answering review questions re-queues the same job, so it isn't counted.
- **Client IP behind a proxy:** `client_ip_header` (default None = TCP peer). The web app
  proxies through Next.js, so in prod the peer is the proxy. Set the header the proxy
  *overwrites* (e.g. `Fly-Client-IP`, or Vercel's `X-Real-IP`). Never a header the client
  can set unchallenged, or the IP limit is free to dodge. Deploy owners: please confirm.
- The SQL counts are soft (two racing requests can both take the last slot): a spend
  guard, not billing.
- `ApiError` takes `headers=` (used for `Retry-After`). 429/503 are declared on both routes,
  so they're in `openapi.json` for the web client.

Tests: `tests/test_ratelimit.py` (bucket + IP unit tests; all three limits through the app
with the DB). Mutation-checked: removing the check-limit call fails 3 tests.

## A1-A5: route tests (`tests/test_routes.py`), 2026-10-05

21 tests through the real app (stub sensors, in-memory store, Postgres; `drain()` plays the
worker): health, 401 without a cookie, cookie flags, happy path to report, upload guards,
IDOR (case B gets 404 on every route for case A's ids), review (409 unless waiting; only
low-confidence fields; page image URL for the field's page), answers (unknown field,
unreadable value never echoed, null agreement_date, requeue then finish), malformed body
(paths only, never values), report cache per locale (composer called once per locale),
delete (files and rows gone).

### Fix: one check per document

`start_check` accepted documents in `uploaded`, the status it sets itself, so a
double-click queued (and paid for) the same lease twice. Now `repo.claim_for_check` flips
`awaiting_upload -> uploaded` in one guarded UPDATE and only the winner enqueues: a second
or simultaneous request gets 409 `already_processed`. To try again, upload again.
Tests: `test_second_check_on_the_same_document_is_409` (failed before the fix) and
`test_two_checks_at_the_same_instant_queue_one_job` (5 at once -> one job).

Note for web: answers are canonical strings (`"3500.00"`, `"2025-07-01"`, `"week"`);
`"$3,500"` is a 422 `invalid_value`. Format before posting.
