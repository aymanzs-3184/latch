# github.md — `.github/` (CI, CODEOWNERS) and `deploy/`

**The enforcement layer.** CODEOWNERS makes folder ownership real; CI makes the
architecture, the contracts and the evaluation gate non-optional; deploy ships `main`.

Suggested bundle: D. Phase 0 (skeleton) → Phase 1.

## Boundaries

- **You own:** `.github/**`, `deploy/**`, `fly.toml`, `mk/tests.mk` (shared with tests).
- **You read:** every `mk/*.mk` target name (CI calls Make targets, never raw commands,
  so owners can change *how* their tests run without touching CI).

## `CODEOWNERS`

People aren't assigned yet, so use GitHub **teams** — one per bundle — and put people in
teams once decided. The file never changes when people move.

```
# Shared surface — needs the whole team (branch protection: 2 approvals)
/CLAUDE.md  /AGENTS.md  /pyproject.toml  /Makefile  /.importlinter  /alembic.ini   @latch/all
/latch/contracts/                     @latch/all
/latch/config/__init__.py             @latch/all
/latch/db/migrations/env.py           @latch/all
/latch/evaluation/thresholds.yaml     @latch/all
/latch/evaluation/baseline.json       @latch/all
/docs/DECISIONS.md  /docs/INTERFACES.md                                         @latch/all

# Bundle A
/latch/rules/  /latch/extraction/  /latch/jobs/  /latch/api/                    @latch/bundle-a
/latch/db/base.py  /latch/db/session.py  /latch/db/repo.py  /latch/testing/     @latch/bundle-a
/latch/db/models/core.py  /latch/db/models/determination.py                     @latch/bundle-a
/latch/db/migrations/versions/core/                                             @latch/bundle-a
/latch/config/rules.py /latch/config/extraction.py /latch/config/jobs.py /latch/config/api.py /latch/config/core.py  @latch/bundle-a
/mk/rules.mk /mk/extraction.mk /mk/jobs.mk /mk/api.mk /mk/core.mk               @latch/bundle-a

# Bundle B
/latch/legal/  /latch/privacy/  /latch/retrieval/  /latch/db/audit.py           @latch/bundle-b
/rulegen/  /mk/rulegen.mk                                                       @latch/bundle-b
/latch/rules/pack/  /latch/rules/tests/golden/generated/                        @latch/bundle-b   # generated; must come AFTER the /latch/rules/ line
/latch/db/models/legal.py  /latch/db/migrations/versions/legal/                 @latch/bundle-b
/latch/config/legal.py /latch/config/privacy.py /latch/config/retrieval.py      @latch/bundle-b
/docs/DATA.md  /docs/LEGAL_REVIEW.md  /docs/PRIVACY.md                          @latch/bundle-b
/mk/legal.mk /mk/privacy.mk /mk/retrieval.mk                                    @latch/bundle-b

# Bundle C
/latch/classifier/  /latch/report/  /web/                                       @latch/bundle-c
/latch/db/models/clauses.py  /latch/db/migrations/versions/clauses/             @latch/bundle-c
/latch/config/classifier.py /latch/config/report.py                             @latch/bundle-c
/mk/classifier.mk /mk/report.mk /mk/web.mk                                      @latch/bundle-c

# Bundle D
/corpus/  /latch/evaluation/  /tests/  /.github/  /deploy/  /fly.toml  /Dockerfile.corpus   @latch/bundle-d
/latch/db/models/evaluation.py  /latch/db/migrations/versions/evaluation/      @latch/bundle-d
/latch/config/evaluation.py                                                     @latch/bundle-d
/mk/corpus.mk /mk/evaluation.mk /mk/tests.mk                                    @latch/bundle-d
```

(Last matching line wins in CODEOWNERS, so the shared entries for files inside owned
folders — `thresholds.yaml`, `baseline.json` — must appear **after** the folder lines.
Move the "Shared surface" block to the bottom when you create the file.)

## Branch protection on `main`

- Require PR; require CODEOWNERS review; 1 approval normally, 2 for `@latch/all` paths
  (enforce via a ruleset on those paths, or by convention + the `@latch/all` owner).
- Required checks: `lint`, `types`, `imports`, `unit (*)`, `db`, `migrations`,
  `architecture`, `eval-gate`, `web`.
- Squash merge only. Enable the **merge queue** instead of "require branch up to date"
  — four people rebasing on each other's merges all day is its own merge-conflict tax.

## `.github/workflows/ci.yml`

```yaml
name: ci
on: { pull_request: {}, push: { branches: [main] }, merge_group: {} }
concurrency: { group: ci-${{ github.ref }}, cancel-in-progress: true }

env: { UV_FROZEN: "1", PYTHONUNBUFFERED: "1" }

jobs:
  lint:     { runs-on: ubuntu-latest, steps: [ *checkout, *uv, { run: make lint } ] }
  types:    { runs-on: ubuntu-latest, steps: [ *checkout, *uv, { run: make types } ] }
  imports:  { runs-on: ubuntu-latest, steps: [ *checkout, *uv, { run: make imports } ] }

  unit:
    runs-on: ubuntu-latest
    strategy:
      fail-fast: false
      matrix:
        pkg: [contracts, config, rules, extraction, jobs, api, legal, privacy,
              retrieval, classifier, report, evaluation, corpus]
    steps:
      - *checkout
      - *uv
      - run: sudo apt-get install -y tesseract-ocr poppler-utils   # extraction/corpus need them
        if: contains(fromJSON('["extraction","corpus"]'), matrix.pkg)
      - run: make test-${{ matrix.pkg }} PYTEST_ARGS='-m "not db and not slow"'

  db:
    runs-on: ubuntu-latest
    services:
      postgres:
        image: pgvector/pgvector:pg16
        env: { POSTGRES_USER: latch, POSTGRES_PASSWORD: latch, POSTGRES_DB: latch_test }
        ports: ["5433:5432"]
        options: --health-cmd "pg_isready -U latch" --health-interval 2s --health-retries 30
    steps:
      - *checkout
      - *uv
      - name: start minio (services can't pass a command, so docker run)
        run: |
          docker run -d -p 9000:9000 -e MINIO_ROOT_USER=latch -e MINIO_ROOT_PASSWORD=latchlatch \
            minio/minio:RELEASE.2024-09-13T20-26-02Z server /data
          ./deploy/scripts/wait-for-minio.sh && ./deploy/scripts/minio-init.sh
      - run: uv run pytest -m db -q

  migrations:   # same services as db
    steps: [ …, { run: make migrations-check } ]     # upgrade heads → check → downgrade base → upgrade

  architecture:
    steps: [ …, { run: make test-architecture } ]    # tests/architecture (+ db service for the DB invariant)

  integration:
    steps: [ …, { run: make test-integration } ]     # needs postgres + minio

  eval-gate:
    runs-on: ubuntu-latest
    steps:
      - *checkout
      - *uv
      - uses: actions/cache@v4
        with: { path: .cache/classifier, key: "onnx-${{ hashFiles('latch/config/classifier.py') }}" }
      - run: make classifier-fetch          # downloads bundle, verifies sha256
      - run: make eval                      # replay mode; exit 1 on gate failure
      - run: cat eval_out/report.md >> "$GITHUB_STEP_SUMMARY"
        if: always()

  web:
    runs-on: ubuntu-latest
    defaults: { run: { working-directory: web } }
    steps:
      - *checkout
      - uses: pnpm/action-setup@v4
      - uses: actions/setup-node@v4
        with: { node-version: 20, cache: pnpm, cache-dependency-path: web/pnpm-lock.yaml }
      - run: pnpm install --frozen-lockfile
      - run: pnpm gen:api && pnpm sync:fixtures && git diff --exit-code
      - run: pnpm typecheck && pnpm lint && pnpm test && pnpm build
      - run: pnpm exec playwright install --with-deps chromium webkit && pnpm e2e
```

(YAML anchors like `*checkout` are illustrative — GitHub Actions doesn't support anchors
across jobs; write the steps out or use a composite action in
`.github/actions/setup-python/action.yml` that does checkout + `astral-sh/setup-uv` +
`uv sync --all-groups`.)

Every job calls a Make target. `mk/tests.mk` defines `test-architecture`,
`test-integration`, `migrations-check`; each folder's `.mk` defines `test-<pkg>` and must
honour `PYTEST_ARGS`.

Optional speed-up once CI takes > 8 min: `dorny/paths-filter` to skip `unit` matrix
entries whose folder didn't change (keep `architecture`, `eval-gate`, `integration` always on).

## Deploy (`deploy/`, `fly.toml`, `.github/workflows/deploy.yml`)

One Fly app, two process groups, Sydney region:

```toml
# fly.toml
app = "latch-api"
primary_region = "syd"
kill_timeout = 30

[build]
  dockerfile = "deploy/Dockerfile"

[deploy]
  release_command = "alembic upgrade heads"

[processes]
  api = "uvicorn latch.api.main:app --host 0.0.0.0 --port 8000 --proxy-headers"
  worker = "python -m latch.jobs"

[http_service]
  internal_port = 8000
  processes = ["api"]
  force_https = true
  [[http_service.checks]]
    path = "/healthz"
    interval = "15s"
    timeout = "3s"
```

`deploy/Dockerfile` (multi-stage): `python:3.12-slim`; apt `tesseract-ocr poppler-utils
libgl1 libglib2.0-0`; `uv sync --frozen --no-dev --group extraction --group classifier
--group privacy`; copy `latch/`, `alembic.ini`; fetch the ONNX bundle at build time with
sha256 verification (so a bad artefact fails the deploy, not the first request). No torch.

`deploy.yml`: on push to `main` after CI passes → `flyctl deploy --remote-only`. Secrets via
`fly secrets set LATCH_…` (never in the repo); `.env.example` lists every key.
Web: Vercel git integration, project root `web/`, env `API_ORIGIN=https://latch-api.fly.dev`,
region `syd1`.

Object store: S3 bucket in `ap-southeast-2` with the `raw/` 1-day lifecycle rule and the
CORS rule from `api.md`, created by `deploy/scripts/bucket-setup.sh` (idempotent).
Postgres: a managed Postgres 16 in Sydney with `vector` and `btree_gist` available.

## Tasks

- **G1 (Phase 0)** `CODEOWNERS`, composite setup action, `ci.yml` with lint/types/imports/
  unit/db/migrations/integration(e2e-stub)/web; branch protection + merge queue.
- **G2** Add `architecture` and `eval-gate` jobs as those land.
- **G3** `deploy/Dockerfile`, `fly.toml`, scripts, `deploy.yml`; first deploy with stubs
  refused in prod (proves the wiring guard).
- **G4** Sentry DSNs, uptime check on `/healthz`.
