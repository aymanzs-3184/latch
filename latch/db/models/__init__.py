"""Imports every partition so Base.metadata is complete (Alembic env.py relies on this)."""

from .clauses import ClauseLabelRow, ClauseRow
from .core import AuditEventRow, Case, Document, DocumentPage, DocumentStatus, Extraction, Job
from .determination import DeterminationRow, FlagRow, ReportCache, RuleResultRow
from .evaluation import EvalCase, EvalRun
from .legal import ActSection, ActVersion, SectionInterval

__all__ = [
    "ActSection",
    "ActVersion",
    "AuditEventRow",
    "Case",
    "ClauseLabelRow",
    "ClauseRow",
    "DeterminationRow",
    "Document",
    "DocumentPage",
    "DocumentStatus",
    "EvalCase",
    "EvalRun",
    "Extraction",
    "FlagRow",
    "Job",
    "ReportCache",
    "RuleResultRow",
    "SectionInterval",
]
