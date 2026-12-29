"""Redaction and retention settings. Owner: privacy."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


class PrivacySettings(BaseModel):
    model_config = ConfigDict(frozen=True)
    raw_retention_hours: int = 24
    derived_retention_days: int = 30  # redacted pages, extraction, clauses
    redact_addresses: bool = True  # D26: the premises address is not one of the six fields
    ner_enabled: bool = False  # Presidio/spaCy person detection in free text (D26, measured)
    ner_min_score: float = 0.6  # Presidio score a PERSON entity needs before the filters
    # D26 (APP 8): "disclosed" = the privacy copy says model processing may be overseas;
    # "forbidden" = every model host must be listed below, or prod refuses to start.
    overseas_model_processing: Literal["disclosed", "forbidden"] = "disclosed"
    in_region_model_hosts: tuple[str, ...] = ()
    audit_retention_days: int = 365 * 7
