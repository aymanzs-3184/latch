# _foundation.md — Phase 0 walking skeleton

**Scope:** every repo-root file, the shared skeleton of every package, and one stub
per port. Done by **one driver** in a single PR (or a short stack of PRs), reviewed
by all four people. Nobody else branches until this merges.

**Exit criterion:** on a clean clone,
`make setup && make dev-up && make migrate && make check && make e2e-stub` passes.
`e2e-stub` uploads `latch/contracts/fixtures/lease_sample.pdf`, runs the full
pipeline through stubs, and fetches a `Report` that validates against the contract.

Why the skeleton matters: after this PR, **every factory, table, settings class,
Make fragment, migration branch and CI job already exists**. Phase 1 work is
"replace the inside of files you own", which is the property that makes merges trivial.

---

## F0. Files created (and who owns them afterwards)

```
CLAUDE.md                          shared (2 approvals)
AGENTS.md -> CLAUDE.md             symlink
README.md                          shared, additive
pyproject.toml                     shared, additive (groups pre-declared)
uv.lock                            generated
Makefile                           shared, frozen (includes mk/*.mk)
mk/{core,rules,extraction,jobs,api,legal,rulegen,privacy,retrieval,
    classifier,report,web,corpus,evaluation,tests}.mk   one per folder
docker-compose.yml                 shared
.env.example                       shared, additive
.importlinter                      shared (2 approvals)
alembic.ini                        shared, frozen
.gitignore  .gitattributes         shared
docs/DECISIONS.md                  append-only (seed with D1..D11 from README)
docs/INTERFACES.md                 append-only
docs/PHASE_NOTES.md                one line: "see docs/phase-notes/"
docs/phase-notes/.gitkeep
docs/requests/.gitkeep
docs/plans/*.md                    these plans
latch/__init__.py                  (empty; __version__ = "0.1.0")
latch/contracts/**                 → contracts.md
latch/config/**                    → config.md
latch/db/**                        → db.md §Phase 0
latch/<every package>/__init__.py  factory + stub (table F4)
latch/<every package>/tests/test_stub_contract.py
latch/jobs/wiring.py               composition root (jobs folder owns afterwards)
tests/architecture/ tests/integration/   skeleton + e2e-stub test
web/                               `create-next-app` skeleton (web owns afterwards)
.github/workflows/ci.yml           → github.md
.github/CODEOWNERS                 → github.md
```

## F1. `pyproject.toml`

All dependency groups are declared now so later additions are one-line edits
inside a group the editor owns.

```toml
[project]
name = "latch"
version = "0.1.0"
requires-python = ">=3.12,<3.13"
dependencies = [
  "pydantic>=2.8,<3", "pydantic-settings>=2.4,<3",
  "fastapi>=0.115", "uvicorn[standard]>=0.30",
  "sqlalchemy[asyncio]>=2.0.30", "asyncpg>=0.29", "alembic>=1.13",
  "pgvector>=0.3", "boto3>=1.34", "pyyaml>=6", "holidays==0.57",
  "babel>=2.15", "structlog>=24", "sentry-sdk[fastapi]>=2",
  "tenacity>=8.5", "httpx>=0.27",
]

[dependency-groups]
dev        = ["pytest>=8", "pytest-asyncio>=0.23", "pytest-socket>=0.7",
              "hypothesis>=6.100", "mypy>=1.11", "ruff>=0.6", "import-linter>=2",
              "types-PyYAML", "boto3-stubs[s3]", "respx>=0.21"]
extraction = ["anthropic>=0.40", "pdfplumber>=0.11", "pypdfium2>=4",
              "pytesseract>=0.3.13", "opencv-python-headless>=4.10",
              "pillow>=10.4", "pillow-heif>=0.18"]
legal      = ["python-docx>=1.1", "beautifulsoup4>=4.12", "lxml>=5"]
privacy    = []                                   # regex-first; add presidio here if chosen
retrieval  = ["sentence-transformers>=3", "rank-bm25>=0.2.2"]
classifier = ["onnxruntime>=1.19", "tokenizers>=0.20", "numpy>=1.26"]
classifier-train = ["torch>=2.4", "transformers>=4.44", "datasets>=2.20",
                    "scikit-learn>=1.5", "optimum[onnxruntime]>=1.21", "accelerate>=0.33"]
corpus     = ["docxtpl>=0.18", "python-docx>=1.1", "opencv-python-headless>=4.10",
              "numpy>=1.26", "faker>=28"]
evaluation = ["pandas>=2.2", "tabulate>=0.9"]
rulegen    = ["anthropic>=0.40", "langextract>=1", "jinja2>=3.1", "yamllint>=1.35",
              "selectolax>=0.3", "word2number>=1.1", "z3-solver>=4.13", "docling>=2"]

[tool.uv]
default-groups = ["dev"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
addopts = "--disable-socket --allow-unix-socket -m 'not network' --strict-markers"
markers = ["db: needs postgres", "slow: >5s", "network: real network (never in CI)"]
testpaths = ["latch", "tests"]

[tool.ruff]
line-length = 100
target-version = "py312"
[tool.ruff.lint]
select = ["E","F","I","B","UP","SIM","RUF","DTZ","S","T20","PL","ANN"]
ignore = ["PLR0913","S101"]           # many-args ok; assert ok in tests
[tool.ruff.lint.per-file-ignores]
"**/tests/**" = ["ANN","PLR2004","S"]

[tool.mypy]
strict = true
plugins = ["pydantic.mypy"]
python_version = "3.12"
```

`DTZ` bans naive datetimes; `T20` bans `print`; `S307` bans `eval`. These enforce
`CLAUDE.md` rules mechanically.

Production images install `--group extraction --group classifier --group privacy`
only. **Torch never ships to Fly** — the classifier runs on ONNX Runtime.

## F2. `Makefile` and `mk/`

```make
# Makefile — frozen after Phase 0. Add targets in mk/<folder>.mk.
SHELL := /bin/bash
.DEFAULT_GOAL := help
UV ?= uv
PY := $(UV) run
include mk/*.mk

.PHONY: help setup dev-up dev-down migrate migration check lint types imports test e2e-stub
help: ; @grep -hE '^[a-zA-Z0-9_-]+:.*## ' $(MAKEFILE_LIST) | sed 's/:.*## /\t/'
setup:     ## install everything
	$(UV) sync --all-groups && (cd web && pnpm install)
dev-up:    ## start postgres+minio
	docker compose up -d --wait
dev-down:  ; docker compose down
migrate:   ## apply every migration branch
	$(PY) alembic upgrade heads
migration: ## make migration SCOPE=legal MSG="..."
	@test -n "$(SCOPE)" && test -n "$(MSG)" || (echo "SCOPE and MSG required"; exit 2)
	LATCH_MIGRATION_SCOPE=$(SCOPE) $(PY) alembic revision --autogenerate \
	  --head=$(SCOPE)@head --version-path=latch/db/migrations/versions/$(SCOPE) -m "$(MSG)"
lint:      ; $(PY) ruff check . && $(PY) ruff format --check .
types:     ; $(PY) mypy latch tests corpus
imports:   ; $(PY) lint-imports
test:      ; $(PY) pytest -q
check: lint types imports test ## everything CI runs except eval
e2e-stub:  ## upload→report through stubs
	$(PY) pytest -q tests/integration/test_e2e_stub.py -m "db"
```

Each `mk/<folder>.mk` starts with at least (CI passes `PYTEST_ARGS`, so honour it):

```make
.PHONY: test-rules
test-rules: ; $(PY) pytest -q latch/rules $(PYTEST_ARGS)
```

`mk/core.mk` also defines `test-contracts` and `test-config` (shared packages);
`mk/tests.mk` defines `test-architecture`, `test-integration`, `migrations-check`.

## F3. `docker-compose.yml`

```yaml
services:
  db:
    image: pgvector/pgvector:pg16
    environment: { POSTGRES_USER: latch, POSTGRES_PASSWORD: latch, POSTGRES_DB: latch }
    ports: ["5433:5432"]          # 5433 on host: avoids a local Postgres on 5432
    healthcheck: { test: ["CMD","pg_isready","-U","latch"], interval: 2s, retries: 30 }
    volumes: [pgdata:/var/lib/postgresql/data]
  minio:
    image: minio/minio:RELEASE.2024-09-13T20-26-02Z
    command: server /data --console-address ":9001"
    environment: { MINIO_ROOT_USER: latch, MINIO_ROOT_PASSWORD: latchlatch }
    ports: ["9000:9000", "9001:9001"]
    healthcheck: { test: ["CMD","mc","ready","local"], interval: 2s, retries: 30 }
  minio-init:
    image: minio/mc
    depends_on: { minio: { condition: service_healthy } }
    entrypoint: >
      sh -c "mc alias set l http://minio:9000 latch latchlatch &&
             mc mb -p l/latch-docs &&
             mc ilm rule add --prefix raw/ --expire-days 1 l/latch-docs"
volumes: { pgdata: {} }
```

A second database `latch_test` is created by `tests/conftest.py` on first run.

## F4. Factories and stubs (one per port)

Every package `__init__.py` exposes exactly the factory below. Signature is frozen.
The stub lives in `latch/<pkg>/_stub.py` and is deleted (or kept for tests) by the
owner once the real implementation lands.

| Factory (`latch/<pkg>/__init__.py`) | Returns (port in `contracts/ports.py`) | Stub behaviour |
|---|---|---|
| `extraction.build_text_layer(s)` | `TextLayerReader` | one page, text from `fixtures/pages.json` |
| `privacy.build_redactor(s)` | `Redactor` | returns pages unchanged, zero spans |
| `extraction.build_extractor(s)` | `Extractor` | returns `fixtures/extraction_ok.json` with `document_id` swapped |
| `extraction.build_segmenter(s)` | `Segmenter` | returns `fixtures/clauses.json` |
| `classifier.build_classifier(s)` | `ClauseClassifier` | every clause `other` / `ok` |
| `rules.build_engine(s)` | `RuleEngine` | `Determination` with zero results, zero flags |
| `legal.build_citation_resolver(s)` | `CitationResolver` | always `None` |
| `report.build_composer(s, citations)` | `ReportComposer` | `fixtures/report_en.json` with ids swapped |
| `privacy.build_audit_sink(s, sm)` | `AuditSink` | writes to `audit_events` (this one is real from day 1 — it is 15 lines) |
| `classifier.build_clause_store(sm)` | `ClauseStore` | real minimal insert |
| `rules.build_determination_store(sm)` | `DeterminationStore` | real minimal insert |
| `api.build_object_store(s)` | `ObjectStore` | real boto3 against MinIO |

Plus two plain functions with frozen signatures (stubs return `0` / do nothing):

| Function | Called by | Implemented by |
|---|---|---|
| `latch.privacy.purge.purge_due(s, sm, store) -> int` | `jobs.runner` hourly tick | privacy |
| `latch.privacy.purge.purge_document(sm, store, document_id) -> None` | `api` `DELETE /v1/documents/{id}` | privacy |

`s` is `latch.config.Settings`; `sm` is an `async_sessionmaker`.

Every stub has `IS_STUB: ClassVar[bool] = True` and a test
`latch/<pkg>/tests/test_stub_contract.py` asserting `isinstance(obj, Port)`
(`runtime_checkable` protocols) and that its output validates. The owner keeps that
test passing with the real implementation — it is the integration guarantee.

## F5. `latch/jobs/wiring.py` (composition root — written once)

```python
from __future__ import annotations
from dataclasses import dataclass, fields
from latch.config import Settings
from latch.contracts import ports
from latch.db.session import make_sessionmaker
from latch import api, classifier, extraction, legal, privacy, report, rules

@dataclass(frozen=True, slots=True)
class Deps:
    store: ports.ObjectStore
    text_layer: ports.TextLayerReader
    redactor: ports.Redactor
    extractor: ports.Extractor
    segmenter: ports.Segmenter
    classifier: ports.ClauseClassifier
    engine: ports.RuleEngine
    citations: ports.CitationResolver
    composer: ports.ReportComposer
    audit: ports.AuditSink
    clause_store: ports.ClauseStore
    determination_store: ports.DeterminationStore

def build_deps(s: Settings) -> Deps:
    sm = make_sessionmaker(s)
    citations = legal.build_citation_resolver(s)
    deps = Deps(
        store=api.build_object_store(s),
        text_layer=extraction.build_text_layer(s),
        redactor=privacy.build_redactor(s),
        extractor=extraction.build_extractor(s),
        segmenter=extraction.build_segmenter(s),
        classifier=classifier.build_classifier(s),
        engine=rules.build_engine(s),
        citations=citations,
        composer=report.build_composer(s, citations),
        audit=privacy.build_audit_sink(s, sm),
        clause_store=classifier.build_clause_store(sm),
        determination_store=rules.build_determination_store(sm),
    )
    stubs = [f.name for f in fields(deps) if getattr(getattr(deps, f.name), "IS_STUB", False)]
    if s.core.env == "prod" and stubs:
        raise RuntimeError(f"refusing to start in prod with stubs: {stubs}")
    return deps
```

Phase 1 owners never edit this file: they change what their factory returns.
Tests and the evaluation harness build their own `Deps(...)` with overrides
(`dataclasses.replace(deps, extractor=replay_extractor)`).

## F6. `.importlinter`

```ini
[importlinter]
root_package = latch
include_external_packages = True

[importlinter:contract:contracts-are-leaves]
name = contracts import nothing from latch
type = forbidden
source_modules = latch.contracts
forbidden_modules = latch.rules, latch.extraction, latch.api, latch.jobs, latch.db,
    latch.legal, latch.retrieval, latch.privacy, latch.classifier, latch.report,
    latch.evaluation, latch.config

[importlinter:contract:engine-is-pure]
name = rule engine does no I/O and calls no model
type = forbidden
source_modules = latch.rules.engine, latch.rules.expr, latch.rules.resolve,
    latch.rules.derive, latch.rules.review, latch.rules.loader
forbidden_modules = httpx, requests, anthropic, openai, sqlalchemy, asyncpg, boto3,
    latch.extraction, latch.classifier, latch.retrieval,
    latch.db, latch.api, latch.jobs
allow_indirect_imports = False

[importlinter:contract:packages-talk-through-contracts]
name = feature packages do not import each other
type = independence
modules = latch.rules, latch.extraction, latch.legal, latch.retrieval,
    latch.privacy, latch.classifier, latch.report
ignore_imports =
    latch.report.** -> latch.legal.eras
    latch.classifier.** -> latch.legal.eras
    latch.retrieval.** -> latch.legal.eras
```

(`rules.store` — the DB writer — lives outside the `engine-is-pure` source list.
Stdlib networking (`socket`, `urllib`) is not reliably visible to import-linter;
`tests/architecture/test_no_network_in_engine.py` covers it at runtime instead.)

## F7. `.env.example`

```
LATCH_CORE__ENV=dev
LATCH_CORE__DATABASE_URL=postgresql+asyncpg://latch:latch@localhost:5433/latch
LATCH_CORE__OBJECT_STORE_ENDPOINT=http://localhost:9000
LATCH_CORE__OBJECT_STORE_BUCKET=latch-docs
LATCH_CORE__OBJECT_STORE_KEY=
LATCH_CORE__OBJECT_STORE_SECRET=
LATCH_CORE__SENTRY_DSN=
LATCH_EXTRACTION__API_KEY=
LATCH_EXTRACTION__MODEL_ID=
LATCH_EXTRACTION__MODE=stub          # stub | live | record | replay
LATCH_CLASSIFIER__MODE=stub          # stub | baseline | onnx
LATCH_RULES__MODE=stub               # stub | real
```

Each package's settings file adds its own keys here (additive, one block per folder,
with a `# --- <folder> ---` header so edits never touch the same lines).

## F8. Session prompts for the driver

- **F-a** "Create pyproject, Makefile, mk/*.mk, docker-compose, .env.example,
  .gitignore, .importlinter per `_foundation.md` F1–F3, F6–F7. Run `make setup` and
  `make lint`."
- **F-b** "Implement `latch/contracts/` exactly as `contracts.md` specifies, with the
  fixtures and the fixture round-trip test."
- **F-c** "Implement `latch/config/` per `config.md`."
- **F-d** "Implement `latch/db/` Phase 0 per `db.md`: base, session, all model
  partitions, alembic with four branches, initial migration per branch, audit trigger."
- **F-e** "Create each package's `__init__.py` factory and `_stub.py` per table F4,
  plus `test_stub_contract.py` for each. Write `latch/jobs/wiring.py` per F5."
- **F-f** "Implement the minimal `latch/jobs/pipeline.py` and `runner.py`, the minimal
  API routes from `contracts/http.py`, and `tests/integration/test_e2e_stub.py`.
  Make `make e2e-stub` pass." (Minimal = happy path only; the owners flesh out.)
- **F-g** "Create `.github/workflows/ci.yml` and `CODEOWNERS` per `github.md`."
