"""Determination -> English Report. See docs/plans/report.md.

Factories are frozen (name + signature). Replace what they return, never rename them.
"""

from latch.config import Settings
from latch.contracts import Locale
from latch.contracts.ports import CitationResolver, ReportComposer

from .compose import Composer

# Locales the composer actually writes. `Locale` (contract) still allows zh-Hans, but only
# English copy exists, so a zh-Hans request is served the English report (P7.3).
REPORT_LOCALES: frozenset[Locale] = frozenset({"en"})


def build_composer(s: Settings, citations: CitationResolver) -> ReportComposer:
    """Build a deterministic composer using the caller's citation resolver."""
    return Composer(citations, s.report)


def served_locale(requested: Locale) -> Locale:
    """The locale a report for `requested` is written in, and so the key it is cached under.

    Callers cache by this, never by the requested locale, so an English report is never
    stored under a `zh-Hans` key.
    """
    return requested if requested in REPORT_LOCALES else "en"


__all__ = ["REPORT_LOCALES", "build_composer", "served_locale"]
