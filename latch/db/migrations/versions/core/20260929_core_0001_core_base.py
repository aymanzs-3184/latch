"""core base: cases, documents, pages, extractions, jobs, determinations, audit.

Revision ID: core_0001
Revises:
Create Date: 2026-09-29

Enum types are created explicitly (autogenerate handles them badly). Adding a value later:
`op.execute("ALTER TYPE outcome ADD VALUE 'x'")` in its own migration, inside
`with op.get_context().autocommit_block():`.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "core_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = ("core",)
depends_on: str | Sequence[str] | None = None

ENUMS: dict[str, tuple[str, ...]] = {
    "document_status": ("awaiting_upload", "uploaded", "processed", "purged"),
    "job_status": ("queued", "running", "needs_input", "succeeded", "failed"),
    "job_stage": ("render", "redact", "extract", "gate", "classify", "rules", "report", "done"),
    "outcome": (
        "compliant",
        "breach",
        "review",
        "not_applicable",
        "insufficient_data",
        "not_assessed",
    ),
}


def _enum(name: str) -> postgresql.ENUM:
    return postgresql.ENUM(*ENUMS[name], name=name, create_type=False)


def _ts(name: str, *, default: bool = True, nullable: bool = False) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        name,
        postgresql.TIMESTAMP(timezone=True),
        server_default=sa.text("now()") if default else None,
        nullable=nullable,
    )


JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    for name, values in ENUMS.items():
        labels = ", ".join(f"'{v}'" for v in values)
        op.execute(f"CREATE TYPE {name} AS ENUM ({labels})")

    op.create_table(
        "audit_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("event_type", sa.String(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("determination_id", sa.Uuid(), nullable=True),
        sa.Column("contract_version", sa.String(), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("payload_sha256", sa.String(), nullable=False),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_events")),
        info={"partition": "core"},
    )
    op.create_index(
        op.f("ix_audit_events_document_id"), "audit_events", ["document_id"], unique=False
    )
    # asyncpg runs one statement per execute.
    op.execute(
        """
        CREATE FUNCTION audit_events_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'audit_events is append-only'; END $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER audit_events_no_update BEFORE UPDATE OR DELETE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION audit_events_immutable()
        """
    )

    op.create_table(
        "cases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(length=32), nullable=False),
        _ts("created_at"),
        _ts("last_seen_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cases")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_cases_token_hash")),
        info={"partition": "core"},
    )
    op.create_table(
        "documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("raw_key", sa.String(), nullable=False),
        sa.Column("content_type", sa.String(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("status", _enum("document_status"), nullable=False),
        _ts("created_at"),
        _ts("purge_derived_after", default=False),
        sa.ForeignKeyConstraint(
            ["case_id"], ["cases.id"], name=op.f("fk_documents_case_id_cases"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_documents")),
        info={"partition": "core"},
    )
    op.create_index(op.f("ix_documents_case_id"), "documents", ["case_id"], unique=False)
    op.create_table(
        "document_pages",
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("text_redacted", sa.String(), nullable=False),
        sa.Column("words", JSONB, nullable=False),
        sa.Column("image_key", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_document_pages_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("document_id", "page", name=op.f("pk_document_pages")),
        info={"partition": "core"},
    )
    op.create_table(
        "extractions",
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("model_id", sa.String(), nullable=False),
        sa.Column("prompt_version", sa.String(), nullable=False),
        _ts("created_at"),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_extractions_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("document_id", name=op.f("pk_extractions")),
        info={"partition": "core"},
    )
    op.create_table(
        "jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("status", _enum("job_status"), nullable=False),
        sa.Column("stage", _enum("job_stage"), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        _ts("run_after"),
        sa.Column("locked_by", sa.String(), nullable=True),
        _ts("heartbeat_at", default=False, nullable=True),
        sa.Column("input", JSONB, nullable=False),
        sa.Column("determination_id", sa.Uuid(), nullable=True),
        sa.Column("error_code", sa.String(), nullable=True),
        sa.Column("error_detail", sa.String(), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_jobs_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_jobs")),
        info={"partition": "core"},
    )
    op.create_index(
        "ix_jobs_claimable",
        "jobs",
        ["run_after"],
        unique=False,
        postgresql_where=sa.text("status = 'queued'"),
    )
    op.create_index(op.f("ix_jobs_document_id"), "jobs", ["document_id"], unique=False)
    op.create_table(
        "determinations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("mode", sa.String(), nullable=False),
        sa.Column("rule_pack_sha", sa.String(), nullable=False),
        sa.Column("engine_version", sa.String(), nullable=False),
        sa.Column("contract_version", sa.String(), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        _ts("created_at"),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_determinations_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name=op.f("fk_determinations_job_id_jobs"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_determinations")),
        sa.UniqueConstraint("job_id", name=op.f("uq_determinations_job_id")),
        info={"partition": "core"},
    )
    op.create_table(
        "flags",
        sa.Column("determination_id", sa.Uuid(), nullable=False),
        sa.Column("flag_id", sa.String(), nullable=False),
        sa.Column("origin", sa.String(), nullable=False),
        sa.Column("outcome", _enum("outcome"), nullable=False),
        sa.Column("severity", sa.String(), nullable=False),
        sa.Column("rule_id", sa.String(), nullable=True),
        sa.Column("clause_id", sa.String(), nullable=True),
        # The architecture rule, enforced in the database as well as the contract validator.
        sa.CheckConstraint(
            "origin = 'rule' OR outcome = 'review'",
            name=op.f("ck_flags_classifier_never_breach"),
        ),
        sa.ForeignKeyConstraint(
            ["determination_id"],
            ["determinations.id"],
            name=op.f("fk_flags_determination_id_determinations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("determination_id", "flag_id", name=op.f("pk_flags")),
        info={"partition": "core"},
    )
    op.create_table(
        "report_cache",
        sa.Column("determination_id", sa.Uuid(), nullable=False),
        sa.Column("locale", sa.String(), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.ForeignKeyConstraint(
            ["determination_id"],
            ["determinations.id"],
            name=op.f("fk_report_cache_determination_id_determinations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("determination_id", "locale", name=op.f("pk_report_cache")),
        info={"partition": "core"},
    )
    op.create_table(
        "rule_results",
        sa.Column("determination_id", sa.Uuid(), nullable=False),
        sa.Column("rule_id", sa.String(), nullable=False),
        sa.Column("rule_version", sa.Integer(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("outcome", _enum("outcome"), nullable=False),
        sa.Column("reason_code", sa.String(), nullable=False),
        sa.Column("anchor_date", sa.Date(), nullable=True),
        sa.ForeignKeyConstraint(
            ["determination_id"],
            ["determinations.id"],
            name=op.f("fk_rule_results_determination_id_determinations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("determination_id", "rule_id", name=op.f("pk_rule_results")),
        info={"partition": "core"},
    )


def downgrade() -> None:
    op.drop_table("rule_results")
    op.drop_table("report_cache")
    op.drop_table("flags")
    op.drop_table("determinations")
    op.drop_index(op.f("ix_jobs_document_id"), table_name="jobs")
    op.drop_index("ix_jobs_claimable", table_name="jobs")
    op.drop_table("jobs")
    op.drop_table("extractions")
    op.drop_table("document_pages")
    op.drop_index(op.f("ix_documents_case_id"), table_name="documents")
    op.drop_table("documents")
    op.drop_table("cases")
    op.execute("DROP TRIGGER audit_events_no_update ON audit_events")
    op.execute("DROP FUNCTION audit_events_immutable()")
    op.drop_index(op.f("ix_audit_events_document_id"), table_name="audit_events")
    op.drop_table("audit_events")
    for name in reversed(ENUMS):
        op.execute(f"DROP TYPE {name}")
