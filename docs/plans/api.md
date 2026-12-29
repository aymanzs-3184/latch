# api.md — `latch/api/`

**The HTTP surface.** Thin: validates input, checks ownership, enqueues jobs,
reads results. No pipeline logic lives here — that is `jobs`. The request/response
shapes are frozen in `latch/contracts/http.py`; this folder implements exactly the
routes listed there and publishes an OpenAPI snapshot the web client generates from.

Suggested bundle: A (movable to C — see README). Phase 1.

## Boundaries

- **You own:** `latch/api/**`, `latch/config/api.py`, `mk/api.mk`.
- **You read:** `latch.contracts`, `latch.config`, `latch.db.repo`, `latch.db.session`,
  `latch.jobs.queue` (enqueue only), `latch.jobs.wiring` (Deps), `latch.jobs.clock`,
  `latch.privacy.purge.purge_document`.
- **You never touch:** `web/` (it consumes your `openapi.json`), `deploy/`.
- **Port you implement:** `ObjectStore` (`build_object_store`) — it lives here because
  presigning is an API concern; the worker reuses it via `Deps`.

## Files

```
latch/api/
  __init__.py          build_object_store(s)
  main.py              create_app(settings, deps) → FastAPI; lifespan builds deps
  deps.py              FastAPI dependencies: settings, sm, deps, current_case, rate limits
  errors.py            ApiError + handlers → ProblemDetail (application/problem+json)
  storage.py           S3ObjectStore (boto3; presign + threaded I/O)
  ratelimit.py         in-memory IP bucket + DB-backed per-case/global budget
  routes/
    documents.py       POST /v1/documents, POST /v1/documents/{id}/checks, DELETE …
    jobs.py            GET /v1/jobs/{id}, GET …/review, POST …/answers
    reports.py         GET /v1/reports/{determination_id}
    health.py          GET /healthz
  openapi.py           `python -m latch.api.openapi` → writes openapi.json (sorted keys)
  openapi.json         committed snapshot — the web client's source of truth
  tests/
```

## App (`main.py`)

```python
def create_app(s: Settings | None = None, deps: Deps | None = None) -> FastAPI:
    s = s or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = s
        app.state.sm = make_sessionmaker(s)
        app.state.deps = deps or build_deps(s)
        yield

    app = FastAPI(
        title="Latch API",
        version=latch.__version__,
        lifespan=lifespan,
        generate_unique_id_function=lambda r: r.name,  # stable operationIds
        docs_url="/docs" if s.core.env != "prod" else None,
    )
    install_error_handlers(app)
    for r in (documents.router, jobs.router, reports.router, health.router):
        app.include_router(r)
    return app


app = create_app()  # uvicorn latch.api.main:app
```

Tests call `create_app(settings, deps=stub_deps)` — never the module-level `app`.

## Same-origin and the case cookie

The web client calls `/api/v1/...` on its own origin; Next.js rewrites
`/api/:path*` → `${API_ORIGIN}/:path*`. So the API sees first-party requests and the
cookie works in Safari. Consequences:
- No CORS middleware in production. (Dev: web also uses rewrites, so none there either.)
- The object-store bucket **does** need CORS for the browser's direct `PUT`:
  `AllowedOrigins=[web origin], AllowedMethods=[PUT], AllowedHeaders=[Content-Type, Content-Length]`.

`current_case` dependency:
```python
async def current_case(request: Request, response: Response, sm = Depends(get_sm)) -> UUID:
    token = request.cookies.get(CASE_COOKIE)
    if token and (case_id := await repo.case_for_token(sm, token)):
        return case_id
    raise ApiError(401, "no_case", "Start by uploading a document.")

async def current_or_new_case(...) -> UUID:   # only POST /v1/documents uses this
    ... create_case() and response.set_cookie(CASE_COOKIE, token, httponly=True,
        secure=s.api.cookie_secure, samesite="lax", max_age=30*24*3600, path="/")
```

Ownership: every `{id}` route loads the row **joined to the case** and returns
**404** when it isn't the caller's (never 403 — don't confirm an id exists).

## Routes

**`POST /v1/documents`** (`CreateDocumentRequest` → 201 `CreateDocumentResponse`)
1. `current_or_new_case`; rate limit (see below).
2. `doc = repo.create_document(... raw_key=f"raw/{case_id}/{doc_id}", status=awaiting_upload,
   purge_derived_after=now + privacy.derived_retention_days)`.
3. `upload = store.presign_put(raw_key, content_type, size_bytes)` — sign `ContentType`
   **and** `ContentLength` so the browser can't upload a different size or type.

**`POST /v1/documents/{id}/checks`** (`StartCheckRequest` → 202 `JobView`)
1. Owned doc, `status == awaiting_upload | uploaded`.
2. `size = await store.head(raw_key)`; missing → 409 `upload_missing`;
   `size != doc.size_bytes` → 409 `upload_mismatch`.
3. Per-case (`rate_limit_checks_per_hour`) and global daily (`daily_check_budget`)
   limits counted from `jobs.created_at` → 429 `rate_limited` / 503 `over_budget`.
4. `assessment_date = clock.assessment_date(s.core.timezone)`;
   `job_id = queue.enqueue_check(sm, doc.id, req, assessment_date)`; doc → `uploaded`.

**`GET /v1/jobs/{id}`** → `JobView` with `poll_after_ms`: 1000 while `running`, 2000
while `queued`, 0 when terminal.

**`GET /v1/jobs/{id}/review`** → `ReviewView`. 409 `not_awaiting_input` unless
`needs_input`. For each field in `extraction.below(threshold)` (∪ required-non-null
missing): `proposed_value`, `confidence`, `bbox`, `kind`, `options` (enum values for
`rent_period`), `page_image_url = store.presign_get(f"derived/{doc}/page-{bbox.page}.png")`
(first page if no bbox).

**`POST /v1/jobs/{id}/answers`** (`AnswersRequest` → 202 `JobView`)
- 409 unless `needs_input`. Keys must be ⊆ the fields under review (422 otherwise).
- Each value through `contracts.types.canonical()` → 422 `invalid_value` with the field name.
- `agreement_date` may not be null.
- Write `input.answers` (merge), `status=queued, stage=gate, attempts=0, run_after=now()`,
  `NOTIFY`. Audit `gate_answer` (field names + canonical values + previous confidences).

**`GET /v1/reports/{determination_id}?locale=en`** → `Report`
1. Owned (determination → document → case).
2. `report_cache` hit → return. Else build `ReportContext` from
   `determination_store.load`, `clause_store.load`, `repo.load_extraction`;
   `composer.compose(ctx, locale)`; insert cache; return.
3. `Cache-Control: private, max-age=300`.

**`DELETE /v1/documents/{id}`** → 204 via `privacy.purge.purge_document`.

**`GET /healthz`** → `SELECT 1` + `{"ok": true, "version": …}`.

## Errors (`errors.py`)

```python
class ApiError(Exception):
    def __init__(self, status: int, code: str, title: str, detail: str | None = None): ...

def install_error_handlers(app: FastAPI) -> None:
    # ApiError → ProblemDetail; RequestValidationError → 422 code="invalid_request"
    # (field paths only, never echo submitted values); unhandled → 500 code="internal"
```

## Storage (`storage.py`)

```python
class S3ObjectStore:                         # implements ObjectStore
    IS_STUB: ClassVar[bool] = False
    def __init__(self, s: CoreSettings, presign_expiry_s: int) -> None:
        self._c = boto3.client("s3", endpoint_url=s.object_store_endpoint,
                               region_name=s.object_store_region, config=Config(signature_version="s3v4"), …)
    def presign_put(self, key, content_type, size_bytes, expires_s=600) -> PresignedUpload:
        url = self._c.generate_presigned_url("put_object", ExpiresIn=expires_s,
              Params={"Bucket": b, "Key": key, "ContentType": content_type, "ContentLength": size_bytes})
        return PresignedUpload(url=url, headers={"Content-Type": content_type}, expires_at=…)
    async def get_bytes(self, key) -> bytes: return await anyio.to_thread.run_sync(self._get, key)
    ...
```

Presigned URLs from MinIO in dev use `http://localhost:9000` — fine for the browser on
the same machine. In prod the bucket is in `ap-southeast-2` (Sydney) with a lifecycle
rule expiring `raw/` after 1 day (set by deploy, documented in `privacy.md`).

## Rate limits (`ratelimit.py`)

- Per-IP token bucket in memory (single API machine; resets on deploy — acceptable):
  20 document creations / hour. Use `request.headers["Fly-Client-IP"]` in prod.
- Per-case and global budget: counted in SQL from `jobs` (survives restarts).
- A check costs ≈ $0.40 of VLM calls; the global budget is a spend circuit-breaker.

## OpenAPI snapshot

- `python -m latch.api.openapi` writes `openapi.json` with `json.dumps(app.openapi(),
  indent=2, sort_keys=True)`.
- `tests/test_openapi_snapshot.py` fails if the committed file differs from the live
  schema ("run `make api-openapi`"). The web folder regenerates its TS types from this
  file in its own CI step, so a route change surfaces as a web type error in the same PR.

## Tests

`httpx.AsyncClient(transport=ASGITransport(app))` with stub `Deps` and a fake
`ObjectStore` (dict-backed); a few `@pytest.mark.db` tests use the real DB.

- Happy path: create → (fake PUT) → start check → job view.
- IDOR: case B gets 404 for case A's document, job, and report.
- Upload guards: missing object, size mismatch.
- Answers: unknown field 422; invalid money 422; null agreement_date 422; requeues.
- Review: 409 when not `needs_input`; URLs presigned for the right page.
- Rate limits: 11th check in an hour → 429; budget exhausted → 503.
- Errors never echo submitted values or document text.
- OpenAPI snapshot.

## Tasks

- **A1** `main.py`, `errors.py`, `deps.py` (cookie/case), `health.py` + tests.
- **A2** `storage.py` + MinIO-backed test (`@pytest.mark.db`), `build_object_store`.
- **A3** `routes/documents.py` + guards + tests.
- **A4** `routes/jobs.py` incl. review/answers + tests.
- **A5** `routes/reports.py` with cache + tests.
- **A6** `ratelimit.py` + tests; OpenAPI snapshot + `make api-openapi`.

## Done when

`make test-api` green; `openapi.json` committed and in sync; the web folder can run
entirely against `openapi.json` + contract fixtures without calling you.
