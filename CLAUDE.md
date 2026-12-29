# CLAUDE.md — Latch central context

> Repo-root file. Every Claude Code / Codex thread reads this first, then the one
> plan file for the folder it is working in (`docs/plans/<folder>.md`).
> Changing this file needs two approvals (it changes every agent's behaviour).
> For Codex: `ln -s CLAUDE.md AGENTS.md`.

## What Latch is

A mobile-web tool that checks a Victorian residential lease (photo or PDF) against
a small set of effective-dated rules from the *Residential Tenancies Act 1997* (Vic)
and tells a student renter what, if anything, is worth acting on.

Pipeline: `UPLOAD → REDACT → EXTRACT → GATE → CLASSIFY → RULES → REPORT`
(see `docs/plans/jobs.md` for the exact stage machine).

## The one architectural rule — the model is a sensor, not a judge

Models read values and tag clauses. Only `latch/rules/engine.py` decides legality.
Concretely, an agent working in this repo must never:

1. Import a model client, HTTP client, database driver, or anything doing I/O from
   `latch/rules/` (enforced by `import-linter` and `tests/architecture/`).
2. Produce `Outcome.BREACH` anywhere except the rule engine. A classifier-originated
   `Flag` with `outcome=BREACH` fails validation in `latch/contracts/determination.py`.
3. Let a value below the confidence threshold (0.85) reach the rule engine unless a
   human typed it (`source="user"`).
4. Put English (or any natural language) in a `Determination`. The engine emits
   `message_key` + `params`; `latch/report/` turns them into words.
5. Do arithmetic in a model prompt. The model reads what is printed
   (e.g. `rent_amount=2686.67`, `rent_period=calendar_month`); conversion to weekly
   rent is deterministic code in `latch/rules/derive.py`.

## Ownership — stay in your lane

Work is split by **folder**, not by person. Each plan file lists:

- **You own** — files you create and edit freely.
- **You read** — modules you import but never edit.
- **You never touch** — everything else.

If you need something from a folder you do not own, **do not edit it**. Create a new
file `docs/requests/<YYYY-MM-DD>-<from-folder>-to-<to-folder>-<topic>.md`
(one file per request, so requests never conflict) describing the need, and code
against the current contract or a local fake in the meantime.

Shared surface (two approvals, change protocol in `docs/INTERFACES.md`):
`latch/contracts/`, `CLAUDE.md`, `docs/DECISIONS.md` (append-only),
`latch/config/__init__.py`, `pyproject.toml`, `Makefile`, `.importlinter`,
`alembic.ini`, `latch/db/migrations/env.py`, `docker-compose.yml`.

## Contracts are frozen after Phase 0

`latch/contracts/` holds every type that crosses a folder boundary
(full spec: `docs/plans/contracts.md`). Rules for agents:

- Import from `latch.contracts`, never from another team's package internals.
- Never edit `latch/contracts/` unless your task explicitly says "contract change".
- Golden examples of every contract object live in `latch/contracts/fixtures/*.json`.
  Test your module against these instead of waiting for the producer to exist.
- The factory for each port is `latch/<pkg>/__init__.py: build_<thing>(settings)`.
  Phase 0 ships a stub behind every factory. Your job is to replace the stub's
  internals; **the factory name and signature never change**.

## Stubs

Every Phase 0 stub class sets `IS_STUB: ClassVar[bool] = True`.
`latch/jobs/wiring.py` refuses to start with `LATCH_CORE__ENV=prod` if any wired
component is a stub. When you replace a stub, delete the flag from your real class.

## Stack and standards

- Python 3.12, `uv`, FastAPI, Pydantic v2, SQLAlchemy 2.0 async + asyncpg,
  Alembic, Postgres 16 (+pgvector), MinIO/S3 locally, Next.js 15 + TypeScript + Tailwind.
- `mypy --strict` clean, `ruff check` + `ruff format` clean. No `# type: ignore`
  without a reason comment.
- **Money is `Decimal`, never `float`.** Parse from `str`, quantise to `0.01`,
  `ROUND_HALF_UP` unless a rule file pins otherwise.
- **Legal dates are `datetime.date`**, never `datetime`. Timestamps are
  timezone-aware UTC (`TIMESTAMPTZ`). Business-day logic uses
  `holidays.AU(subdiv="VIC")` pinned in `pyproject.toml`.
- No `eval`/`exec`. Rule expressions go through `latch/rules/expr.py`.
- No `print`. Use `logging.getLogger(__name__)`; logs are JSON; **never log
  document text, extracted values, names, or file bytes** — log ids and hashes.
- Pure functions where possible; I/O at the edges; dependency-inject via factories.
- Pydantic models crossing a boundary are `frozen=True`.

## Tests

- Unit tests live in the package: `latch/<pkg>/tests/test_*.py`.
- Cross-cutting tests: `tests/architecture/`, `tests/integration/` (validation folder only).
- Markers: `@pytest.mark.db` (needs Postgres), `@pytest.mark.slow`,
  `@pytest.mark.network` (real network — never runs in CI). `pytest-socket`
  disables sockets by default; DB tests re-enable localhost only.
- Every bug fix lands with a test that failed before the fix.

## Commands

```
make setup          # uv sync --all-groups, pnpm install in web/
make dev-up         # docker compose up -d (postgres on 5433, minio on 9000/9001)
make migrate        # alembic upgrade heads   (plural — see db.md)
make check          # ruff + mypy + import-linter + all unit tests
make test-<pkg>     # e.g. make test-rules — one package only (fast loop)
make e2e-stub       # upload fixture → report with stubs; must always pass on master
make eval           # evaluation harness in fixture-replay mode (no network)
make api-openapi    # regenerate latch/api/openapi.json snapshot
```

Per-folder targets live in `mk/<folder>.mk`, included by the root `Makefile`.
Add targets to your own `.mk` file, never to the root `Makefile`.

## Database migrations

Each table partition has its **own Alembic branch** and its own versions folder:
`latch/db/migrations/versions/{core,legal,clauses,evaluation}/`.
Generate with the scope helper so autogenerate only sees your tables:

```
make migration SCOPE=legal MSG="add act_sections"
```

Never generate a migration in another partition's folder. `alembic upgrade heads`
applies all branches. Details: `docs/plans/db.md`.

## Git

- The default branch is **`master`** (not `main`): MRs target it and every command below uses it.
- Branch: `<folder>/<short-topic>` (e.g. `rules/bond-maximum`).
- Small PRs, rebased on `master` at least daily. CI must be green.
- `uv.lock` conflict: never hand-merge. `git checkout origin/master -- uv.lock && uv lock`.
- `web/pnpm-lock.yaml` has one owning folder; same rule if it ever conflicts.
- Never commit: `corpus/out/`, `data/`, model weights, `.env`, real leases.
- Append to `docs/DECISIONS.md` (next `D<n>`) for any decision another folder
  would need to know about. Never edit an existing entry.

## Before you say "done"

1. `make check` passes. `make e2e-stub` passes.
2. Only files you own changed (`git diff --name-only origin/master`).
3. New behaviour has tests; public functions have docstrings stating units
   (dollars? weekly? inclusive/exclusive dates?).
4. `docs/PHASE_NOTES.md` is **not** edited by you; instead write your handover
   note to `docs/phase-notes/<folder>.md` (one file per folder).
