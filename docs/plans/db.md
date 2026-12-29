# db.md — `latch/db/`

The database folder is **partitioned by file**. Phase 0 creates every file and every
table's first version; afterwards each file has a single owning folder.

| File | Owning folder | Alembic branch |
|---|---|---|
| `base.py`, `session.py`, `repo.py` | db (bundle A) | — |
| `models/core.py` | db (bundle A) | `core` |
| `models/determination.py` | rules/jobs (bundle A) | `core` |
| `models/legal.py` | legal (bundle B) | `legal` |
| `models/clauses.py` | classifier (bundle C) | `clauses` |
| `models/evaluation.py` | evaluation (bundle D) | `evaluation` |
| `audit.py` | privacy (bundle B) | table lives in `core` (see below) |
| `migrations/env.py`, `alembic.ini` | shared, frozen after Phase 0 | — |
| `migrations/versions/<branch>/` | that branch's owner | — |
| `latch/testing/db.py` | db (bundle A) | — pytest plugin |

**Cross-partition foreign keys are allowed only to `documents.id` and `cases.id`.**

---

## `base.py`

```python
from datetime import datetime
from typing import Any
from sqlalchemy import MetaData
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP
from sqlalchemy.orm import DeclarativeBase

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}  # deterministic names → autogenerate diffs are stable across machines


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)
    type_annotation_map = {dict[str, Any]: JSONB, datetime: TIMESTAMP(timezone=True)}


def partition(name: str, *args: Any) -> tuple[Any, ...]:
    """__table_args__ helper: tags a table with its migration branch."""
    return (*args, {"info": {"partition": name}})


def pg_enum(enum_cls: type, name: str) -> "sa.Enum":
    """Native PG ENUM storing .value strings. create_type=False: migrations create types explicitly."""
    return sa.Enum(
        enum_cls,
        name=name,
        values_callable=lambda e: [m.value for m in e],
        native_enum=True,
        create_type=False,
        validate_strings=True,
    )
```

Enum rule: PG enum types are created with explicit `op.execute("CREATE TYPE …")` in
migrations (autogenerate handles them badly). **Adding a value** needs
`op.execute("ALTER TYPE outcome ADD VALUE 'x'")` in its own migration, outside a
transaction block (`with op.get_context().autocommit_block():`).

## `session.py`

```python
_engines: dict[str, AsyncEngine] = {}


def make_engine(s: Settings) -> AsyncEngine:
    url = s.core.database_url
    if url not in _engines:
        _engines[url] = create_async_engine(
            url, pool_size=s.core.db_pool_size, pool_pre_ping=True, future=True
        )
    return _engines[url]


def make_sessionmaker(s: Settings) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(make_engine(s), expire_on_commit=False)


@asynccontextmanager
async def transaction(sm: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    async with sm() as session, session.begin():
        yield session
```

Convention: stores receive the sessionmaker at construction and open one
`transaction()` per public method. No session is ever passed across a folder boundary.

## Tables — `models/core.py` (branch `core`)

```python
class Case(Base):
    __tablename__ = "cases"
    __table_args__ = partition("core")
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)  # sha256(token)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())


class DocumentStatus(StrEnum):
    AWAITING_UPLOAD = "awaiting_upload"
    UPLOADED = "uploaded"
    PROCESSED = "processed"
    PURGED = "purged"


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = partition("core")
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    case_id: Mapped[UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    raw_key: Mapped[str]  # raw/<case>/<doc>  — lifecycle-expired
    content_type: Mapped[str]
    size_bytes: Mapped[int]
    sha256: Mapped[str | None]
    page_count: Mapped[int | None]
    status: Mapped[DocumentStatus] = mapped_column(pg_enum(DocumentStatus, "document_status"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    purge_derived_after: Mapped[datetime]  # set at creation from privacy settings


class DocumentPage(Base):  # REDACTED text only
    __tablename__ = "document_pages"
    __table_args__ = partition("core")
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    page: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str]  # pdf_text_layer | ocr
    text_redacted: Mapped[str]
    words: Mapped[dict[str, Any]]  # {"words": [...]} redacted Word list
    image_key: Mapped[str]  # derived/<doc>/page-<n>.png (painted)


class Extraction(Base):
    __tablename__ = "extractions"
    __table_args__ = partition("core")
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    payload: Mapped[dict[str, Any]]  # LeaseExtraction.model_dump(mode="json")
    model_id: Mapped[str]
    prompt_version: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = partition(
        "core",
        Index("ix_jobs_claimable", "run_after", postgresql_where=text("status = 'queued'")),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str]  # "check" | "purge"   (text, not enum: cheap to extend)
    status: Mapped[JobStatus] = mapped_column(pg_enum(JobStatus, "job_status"))
    stage: Mapped[Stage] = mapped_column(pg_enum(Stage, "job_stage"))
    attempts: Mapped[int] = mapped_column(default=0)
    run_after: Mapped[datetime] = mapped_column(server_default=func.now())
    locked_by: Mapped[str | None]
    heartbeat_at: Mapped[datetime | None]
    input: Mapped[dict[str, Any]]  # StartCheckRequest JSON (+ answers once given)
    determination_id: Mapped[UUID | None]
    error_code: Mapped[str | None]
    error_detail: Mapped[str | None]  # never contains document text
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class AuditEventRow(Base):
    """Written ONLY via latch.db.audit (privacy folder). Deliberately no FK to documents:
    purging a document must not delete its audit trail (the trail holds no PII)."""

    __tablename__ = "audit_events"
    __table_args__ = partition("core")
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    event_type: Mapped[str]
    document_id: Mapped[UUID] = mapped_column(index=True)
    job_id: Mapped[UUID | None]
    determination_id: Mapped[UUID | None]
    contract_version: Mapped[str]
    payload: Mapped[dict[str, Any]]
    payload_sha256: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
```

Immutability — in the `core` base migration:

```sql
CREATE FUNCTION audit_events_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'audit_events is append-only'; END $$;
CREATE TRIGGER audit_events_no_update BEFORE UPDATE OR DELETE ON audit_events
FOR EACH ROW EXECUTE FUNCTION audit_events_immutable();
```

(Retention of audit rows beyond 7 years is a `TRUNCATE`-by-partition job for later;
out of MVP scope. Note it in `docs/DECISIONS.md`.)

## Tables — `models/determination.py` (branch `core`)

```python
class DeterminationRow(Base):
    __tablename__ = "determinations"
    __table_args__ = partition("core")
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)  # public determination_id
    job_id: Mapped[UUID] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), unique=True)
    document_id: Mapped[UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    mode: Mapped[str]
    rule_pack_sha: Mapped[str]
    engine_version: Mapped[str]
    contract_version: Mapped[str]
    payload: Mapped[dict[str, Any]]  # Determination JSON — the source of truth
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class RuleResultRow(Base):  # denormalised for SQL analytics only
    __tablename__ = "rule_results"
    __table_args__ = partition("core")
    determination_id: Mapped[UUID] = mapped_column(
        ForeignKey("determinations.id", ondelete="CASCADE"), primary_key=True
    )
    rule_id: Mapped[str] = mapped_column(primary_key=True)
    rule_version: Mapped[int | None]
    enabled: Mapped[bool]
    outcome: Mapped[Outcome] = mapped_column(pg_enum(Outcome, "outcome"))
    reason_code: Mapped[str]
    anchor_date: Mapped[date | None]


class FlagRow(Base):
    __tablename__ = "flags"
    __table_args__ = partition(
        "core",
        CheckConstraint("origin = 'rule' OR outcome = 'review'", name="classifier_never_breach"),
    )
    determination_id: Mapped[UUID] = mapped_column(
        ForeignKey("determinations.id", ondelete="CASCADE"), primary_key=True
    )
    flag_id: Mapped[str] = mapped_column(primary_key=True)
    origin: Mapped[str]
    outcome: Mapped[Outcome] = mapped_column(pg_enum(Outcome, "outcome"))
    severity: Mapped[str]
    rule_id: Mapped[str | None]
    clause_id: Mapped[str | None]


class ReportCache(Base):
    __tablename__ = "report_cache"
    __table_args__ = partition("core")
    determination_id: Mapped[UUID] = mapped_column(
        ForeignKey("determinations.id", ondelete="CASCADE"), primary_key=True
    )
    locale: Mapped[str] = mapped_column(primary_key=True)
    payload: Mapped[dict[str, Any]]
```

Note the `classifier_never_breach` CHECK: the architecture rule is enforced in the
contract validator **and** in the database.

## Tables — `models/legal.py` (branch `legal`)

```python
class ActVersion(Base):
    __tablename__ = "act_versions"
    __table_args__ = partition("legal")
    act_id: Mapped[str] = mapped_column(primary_key=True)
    version_no: Mapped[int] = mapped_column(primary_key=True)
    effective_from: Mapped[date]
    effective_to: Mapped[date | None]  # exclusive
    source_url: Mapped[str]
    retrieved_at: Mapped[datetime]
    sha256: Mapped[str]  # of the downloaded DOCX


class ActSection(Base):
    __tablename__ = "act_sections"
    __table_args__ = partition("legal")
    act_id: Mapped[str] = mapped_column(primary_key=True)
    version_no: Mapped[int] = mapped_column(primary_key=True)
    section_id: Mapped[str] = mapped_column(primary_key=True)
    heading: Mapped[str]
    body: Mapped[str]
    text_sha: Mapped[str]  # sha256 of NORMALISED heading+body


class SectionInterval(Base):  # DERIVED by latch.legal.diff — never hand-written
    __tablename__ = "section_intervals"
    __table_args__ = partition(
        "legal",
        Index("ix_section_intervals_lookup", "act_id", "section_id", "valid_from"),
        ExcludeConstraint(
            ("act_id", "="),
            ("section_id", "="),
            (text("daterange(valid_from, valid_to, '[)')"), "&&"),
            name="no_overlap",
            using="gist",
        ),  # needs btree_gist extension
    )
    act_id: Mapped[str] = mapped_column(primary_key=True)
    section_id: Mapped[str] = mapped_column(primary_key=True)
    valid_from: Mapped[date] = mapped_column(primary_key=True)
    valid_to: Mapped[date | None]  # exclusive; NULL = current
    text_sha: Mapped[str]
    first_ver: Mapped[int]
    last_ver: Mapped[int]
```

Phase 2 adds `legal_chunks` in the same branch (see `retrieval.md`); the `legal`
base migration runs `CREATE EXTENSION IF NOT EXISTS vector` and `btree_gist` now so
nobody has to add extensions later.

## Tables — `models/clauses.py` (branch `clauses`, depends on `core`)

```python
class ClauseRow(Base):
    __tablename__ = "clauses"
    __table_args__ = partition("clauses")
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    clause_id: Mapped[str] = mapped_column(primary_key=True)
    ordinal: Mapped[int]
    text_redacted: Mapped[str]
    page: Mapped[int | None]
    bbox: Mapped[dict[str, Any] | None]
    item_ref: Mapped[str | None]
    section: Mapped[str]


class ClauseLabelRow(Base):
    __tablename__ = "clause_labels"
    __table_args__ = partition("clauses")
    document_id: Mapped[UUID] = mapped_column(primary_key=True)
    clause_id: Mapped[str] = mapped_column(primary_key=True)
    model_id: Mapped[str] = mapped_column(primary_key=True)
    category: Mapped[ClauseCategory] = mapped_column(pg_enum(ClauseCategory, "clause_category"))
    risk: Mapped[Risk] = mapped_column(pg_enum(Risk, "clause_risk"))
    category_scores: Mapped[dict[str, Any]]
    risk_score: Mapped[float]
    # composite FK to clauses(document_id, clause_id) ON DELETE CASCADE
```

## Tables — `models/evaluation.py` (branch `evaluation`)

```python
class EvalRun(Base):
    __tablename__ = "eval_runs"
    __table_args__ = partition("evaluation")
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    git_sha: Mapped[str]
    mode: Mapped[str]  # replay | live
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]
    config: Mapped[dict[str, Any]]  # model ids, rule_pack_sha, thresholds
    metrics: Mapped[dict[str, Any]]
    passed: Mapped[bool | None]


class EvalCase(Base):
    __tablename__ = "eval_cases"
    __table_args__ = partition("evaluation")
    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("eval_runs.id", ondelete="CASCADE"), primary_key=True
    )
    case_id: Mapped[str] = mapped_column(primary_key=True)
    tier: Mapped[str]
    source: Mapped[str]
    era: Mapped[str]
    expected: Mapped[dict[str, Any]]
    actual: Mapped[dict[str, Any]]
    abstained: Mapped[bool]
```

(The harness also writes a JSON report file; the DB tables are for trend queries.
If nobody needs trends by week 3, the harness may skip the DB entirely.)

## `repo.py` (core queries — bundle A)

```python
async def create_case(sm) -> tuple[UUID, str]                     # (case_id, raw token)
async def case_for_token(sm, token: str) -> UUID | None           # constant-time via hash lookup
async def create_document(sm, case_id, req: CreateDocumentRequest, purge_after) -> Document
async def document_for_case(sm, document_id, case_id) -> Document | None
async def get_document(sm, document_id) -> Document | None          # internal use (worker, purge)
async def set_document_meta(sm, document_id, *, sha256, page_count, status) -> None
async def save_pages(sm, document_id, pages: Sequence[PageText], image_keys: Sequence[str]) -> None
async def load_pages(sm, document_id) -> list[PageText] | None
async def save_extraction(sm, x: LeaseExtraction) -> None          # upsert
async def load_extraction(sm, document_id) -> LeaseExtraction | None
async def delete_document_rows(sm, document_id) -> None            # cascades derived rows
```

Tokens: `secrets.token_urlsafe(32)`, stored as `sha256(token)`. The raw token only
ever exists in the cookie.

## Migrations — one Alembic branch per partition

```
latch/db/migrations/
  env.py                (frozen after Phase 0)
  script.py.mako
  versions/
    core/         0001_core_base.py         branch_labels=("core",)
    legal/        0001_legal_base.py        branch_labels=("legal",)
    clauses/      0001_clauses_base.py      branch_labels=("clauses",), depends_on=core base
    evaluation/   0001_evaluation_base.py   branch_labels=("evaluation",)
```

`alembic.ini`:

```ini
[alembic]
script_location = latch/db/migrations
version_locations = %(here)s/latch/db/migrations/versions/core %(here)s/latch/db/migrations/versions/legal %(here)s/latch/db/migrations/versions/clauses %(here)s/latch/db/migrations/versions/evaluation
version_path_separator = space
file_template = %%(year)d%%(month).2d%%(day).2d_%%(rev)s_%%(slug)s
```

`env.py` essentials (async template, plus the scope filter):

```python
import os
from latch.db.base import Base
import latch.db.models  # noqa: F401  — models/__init__ imports ALL partitions

SCOPE = os.environ.get("LATCH_MIGRATION_SCOPE")  # core | legal | clauses | evaluation


def _partition_of(table_name: str) -> str | None:
    t = Base.metadata.tables.get(table_name)
    return None if t is None else t.info.get("partition")


def include_object(obj, name, type_, reflected, compare_to):  # noqa: ANN001
    if SCOPE is None:
        return True
    table = name if type_ == "table" else getattr(getattr(obj, "table", None), "name", None)
    if table is None:
        return False
    part = _partition_of(table)
    return part == SCOPE  # tables in the DB but not in metadata (part None) are ignored


context.configure(
    ...,
    target_metadata=Base.metadata,
    include_object=include_object,
    compare_type=True,
    render_as_batch=False,
)
```

Why this removes the "two heads" problem: each branch has its own head by design.
`alembic upgrade heads` applies all of them; two people adding migrations the same
day touch different folders and different branches. The only ordering constraint
(clauses → documents) is declared once with `depends_on`.

CI check (in `tests.md`): on an empty DB, `alembic upgrade heads` succeeds, then
`alembic check` reports no pending autogenerate diff, then `alembic downgrade base`
succeeds (every migration has a working `downgrade`).

## `latch/testing/db.py` (pytest plugin, registered in root `conftest.py`)

```python
@pytest.fixture(scope="session")
def pg_url() -> (
    str
): ...  # LATCH_TEST_DATABASE_URL or …localhost:5433/latch_test; creates DB if absent


@pytest.fixture(scope="session")
async def migrated(pg_url) -> str: ...  # runs `alembic upgrade heads` once per session


@pytest.fixture
async def sm(migrated) -> async_sessionmaker[AsyncSession]: ...


@pytest.fixture
async def clean_db(sm) -> AsyncIterator[async_sessionmaker]:
    """TRUNCATE every non-legal table … RESTART IDENTITY CASCADE before the test.
    Use for anything multi-connection (worker claim tests). audit_events is truncated
    with the trigger disabled: ALTER TABLE audit_events DISABLE TRIGGER USER."""
```

DB tests are marked `@pytest.mark.db` and re-enable localhost sockets
(`@pytest.mark.allow_hosts(["127.0.0.1", "::1"])`).

## Tasks

- **DB-1 (Phase 0)** base, session, all five model files with the tables above,
  `models/__init__.py` importing all, four base migrations written by hand
  (enum types, extensions, audit trigger), `alembic.ini`, `env.py`, testing plugin.
  Done when `make migrate`, `alembic check`, and `alembic downgrade base` all pass.
- **DB-2** `repo.py` with tests (`@pytest.mark.db`).
- **DB-3** purge helper `delete_document_rows` + test that audit rows survive a purge.
