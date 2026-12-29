"""Partition `core`: determinations, denormalised results/flags, report cache.
Owner: rules/jobs (bundle A)."""

from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from latch.contracts import Outcome
from latch.db.base import Base, partition, pg_enum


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
