"""The localised report shown to the student. The only contract that holds prose."""

from __future__ import annotations

from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from .types import Locale, Outcome, Severity


class Verdict(StrEnum):
    ISSUES_FOUND = "issues_found"  # >=1 enabled-rule BREACH
    WORTH_ASKING = "worth_asking"  # no BREACH, >=1 REVIEW
    NO_ISSUES_IN_SCOPE = "no_issues_in_scope"
    COULD_NOT_ASSESS = "could_not_assess"  # every enabled rule INSUFFICIENT_DATA/NOT_ASSESSED


class ReportItem(BaseModel):
    model_config = ConfigDict(frozen=True)
    flag_id: str
    outcome: Outcome
    severity: Severity
    title: str
    body: str
    quoted_clause: str | None = None
    citation_label: str | None = None  # "s 31, Residential Tenancies Act 1997 (Vic), as in …"
    citation_excerpt: str | None = None  # <= 400 chars of SectionText.body
    next_action: str


class Referral(BaseModel):
    model_config = ConfigDict(frozen=True)
    key: str  # "cav", "rdrv", "tenants_vic"
    name: str
    url: str
    reason: str


class Report(BaseModel):
    model_config = ConfigDict(frozen=True)
    document_id: UUID
    locale: Locale
    verdict: Verdict
    headline: str
    summary: str
    items: tuple[ReportItem, ...]
    checked: tuple[str, ...]  # plain-language list of what was checked
    not_checked: tuple[str, ...]  # and what was not — always non-empty
    referrals: tuple[Referral, ...]
    disclaimer: str
    rule_pack_sha: str
    engine_version: str
