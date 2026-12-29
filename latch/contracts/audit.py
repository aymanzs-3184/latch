"""Audit events. Payload keys are allow-listed per event type by latch.db.audit."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, JsonValue

from .types import CONTRACT_VERSION

AuditEventType = Literal["extraction", "gate_answer", "determination", "report", "purge"]


class AuditEvent(BaseModel):
    model_config = ConfigDict(frozen=True)
    event_type: AuditEventType
    document_id: UUID
    job_id: UUID | None = None
    determination_id: UUID | None = None
    contract_version: str = CONTRACT_VERSION
    payload: dict[str, JsonValue]  # allow-listed keys only — enforced by latch.db.audit
