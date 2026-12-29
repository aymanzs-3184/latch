# Phase 0 — foundation handover

**Exit criterion met** on a clean Docker volume:
`make setup && make dev-up && make migrate && make check && make e2e-stub` all pass
(109 unit/db tests; e2e uploads `lease_sample.pdf` through a real presigned PUT to MinIO,
drains the worker through every stage, and fetches a contract-valid `Report`).
`make migrations-check` (upgrade heads → check → downgrade base → upgrade) also passes.

## What exists

- Every file in `_foundation.md` F0: root config, `mk/*.mk`, contracts + golden fixtures,
  config, db (5 model partitions, 4 Alembic branches, audit trigger, test plugin), a
  factory + stub + `test_stub_contract.py` per package, `jobs/wiring.py`, a minimal
  pipeline/queue/runner, all 8 API routes, OpenAPI snapshot, CI, CODEOWNERS, `web/` skeleton.
- Real from day 1 (not stubs): `SqlAuditSink`, `SqlClauseStore`, `SqlDeterminationStore`,
  `S3ObjectStore`, and `privacy.purge.purge_document` (a 204 that didn't delete would be a
  privacy lie). `purge_due` is a stub returning 0.
- Fixtures tell one story: rent $2,686.67/calendar month, bond $3,500.00 → bond over the
  one-month cap (`determination_breach.json`), plus a carpet-cleaning fee flagged REVIEW.

## Deviations from the plans (please review)

| Where | Plan said | Did | Why |
|---|---|---|---|
| `docker-compose.yml`, CI | `minio/minio`, `minio/mc` | `pgsty/minio` (D13) | MinIO images no longer pull from Docker Hub / quay.io |
| `Makefile` `dev-up` | `docker compose up -d --wait` | wait on `db minio`, then `run --rm minio-init` | Compose v5 `--wait` exits 1 when a one-shot container exits |
| `Makefile` `help` | `grep '...:.*## '` | `grep '...:[^#]*## '` | the original listed the help rule itself |
| `Makefile` `SHELL` | `/bin/bash` | `bash.exe` on Windows, `/bin/bash` elsewhere | GNU make on Windows can't resolve `/bin/bash` |
| `.importlinter` | comma-separated multi-line lists | one module per line | import-linter parsed the plan's form as one module name |
| `.github/CODEOWNERS` | several paths per line | one path per line | GitHub reads only the first token as the pattern |
| CI trigger | `main` | `master` | this repo's default branch is `master` (CLAUDE.md still says `main`) |
| CI setup | `uv sync --all-groups` | `--no-group classifier-train` | torch never runs in CI; saves minutes per job |
| `pyproject.toml` | — | hatchling build, `tzdata`, mypy override for tests, asyncpg ignore | editable install; zoneinfo on Windows; ruff exempts tests from ANN so mypy does too |
| `AGENTS.md` | symlink to `CLAUDE.md` | one-line pointer file | symlinks need Developer Mode on Windows |
| `latch/rules/{engine,expr,…}.py` | — | docstring-only placeholders | import-linter needs the `engine-is-pure` source modules to exist |
| `latch/retrieval` | no factory in F4 | `build_retriever(s)` stub | the `Retriever` port exists; gives the folder a contract test |
| `latch/testing/db.py` | disable the audit trigger before TRUNCATE | not needed | TRUNCATE doesn't fire row-level triggers |
| pytest sockets | `--disable-socket` | + loopback-only for `db` tests (all tests on Windows) | asyncio on Windows needs a loopback socketpair; still no real network |

## Not done in Phase 0 (by design)

- `make eval` is a placeholder; the `eval-gate` CI job arrives with G2.
- Rate limiting (A6), strict audit payload schemas (privacy), `deploy/Dockerfile` + `fly.toml` (G3).
- Branch protection / merge queue / GitHub teams must be configured in GitHub settings.
