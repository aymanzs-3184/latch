"""Retention deadlines, computed from `PrivacySettings`. See docs/plans/privacy.md.

| Data | Lifetime |
|---|---|
| Original upload, `raw/<case>/<doc>` | `raw_retention_hours` (24); bucket lifecycle backs it up |
| Painted pages, redacted text, extraction, clauses, determination | `derived_retention_days` (30) |
| Audit events | `audit_retention_days` (7 years), no PII by construction |

Pure functions of a timezone-aware UTC `now`; nothing here reads a clock.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from latch.config.privacy import PrivacySettings


def purge_derived_after(created_at: datetime, s: PrivacySettings) -> datetime:
    """When a document's derived data (rows + painted pages) falls due for purging."""
    return created_at + timedelta(days=s.derived_retention_days)


def raw_expires_at(created_at: datetime, s: PrivacySettings) -> datetime:
    """When the original upload must be gone even if processing never finished."""
    return created_at + timedelta(hours=s.raw_retention_hours)


@dataclass(frozen=True, slots=True)
class Cutoffs:
    """The instants one purge tick compares against (all timezone-aware UTC).

    - `raw_before`: a document created before this has outlived `raw_retention_hours`.
    - `raw_window_start`: the raw sweep only looks at documents created after this. Twice
      the raw lifetime gives every document ~24 hourly chances to have its upload removed;
      anything older has had them, and the bucket lifecycle has expired it anyway.
    - `idle_case_before`: a case with no documents, last seen before this, is deleted.
    """

    now: datetime
    raw_before: datetime
    raw_window_start: datetime
    idle_case_before: datetime


def cutoffs(now: datetime, s: PrivacySettings) -> Cutoffs:
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware UTC")
    raw = timedelta(hours=s.raw_retention_hours)
    return Cutoffs(
        now=now,
        raw_before=now - raw,
        raw_window_start=now - 2 * raw,
        idle_case_before=now - timedelta(days=s.derived_retention_days),
    )


__all__ = ["Cutoffs", "cutoffs", "purge_derived_after", "raw_expires_at"]
