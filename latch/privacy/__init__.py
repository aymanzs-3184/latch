"""Privacy: redaction, retention, purge, and the audit sink.

Factories are frozen (name + signature). Replace what they return, never rename them.
"""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.config import Settings
from latch.contracts.ports import AuditSink, Redactor
from latch.db.audit import SqlAuditSink

from .redact import RuleBasedRedactor


def build_redactor(s: Settings) -> Redactor:
    """The label-anchored, regex-first redactor (docs/plans/privacy.md).

    `privacy.redact_addresses` (default on, D26) adds the premises and other addresses.
    `privacy.ner_enabled` adds free-text names through Presidio + spaCy (`ner.py`); if that
    backend or its model is missing it fails loudly at startup rather than quietly running
    without the protection it asked for.
    """
    detector = None
    if s.privacy.ner_enabled:
        try:
            from .ner import PresidioPersonDetector  # noqa: PLC0415 - spaCy only when asked for

            detector = PresidioPersonDetector(min_score=s.privacy.ner_min_score)
        except (ImportError, OSError) as e:
            raise RuntimeError(
                "privacy.ner_enabled is set, but the NER backend cannot load; "
                "install the privacy dependency group (presidio-analyzer, spacy, "
                "en_core_web_sm)"
            ) from e
    return RuleBasedRedactor(redact_addresses=s.privacy.redact_addresses, person_detector=detector)


def build_audit_sink(s: Settings, sm: async_sessionmaker[AsyncSession]) -> AuditSink:
    return SqlAuditSink(sm)


__all__ = ["build_audit_sink", "build_redactor"]
