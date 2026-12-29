"""Partition `evaluation`: harness runs for trend queries. Owner: evaluation (bundle D)."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from latch.db.base import Base, partition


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
