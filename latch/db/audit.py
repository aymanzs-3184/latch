"""SqlAuditSink — the only writer of audit_events. Owner: privacy (bundle B).

Payload schemas are strict (docs/plans/privacy.md "Audit"): every event type has a model
with `extra="forbid"`, and every free string is `Short` (<= 64 chars), so nothing can be
written that is not on the list and there is no room for document text.

The schemas accept exactly what today's producers send — `latch/jobs/stages.py`
(extraction, determination, report), `latch/api/routes/jobs.py` (gate_answer) and
`latch/privacy/purge.py` (purge). The determination result also accepts the richer fields
the plan lists (version, anchor, inputs, computed…), all optional, so the producer can grow
into them without a schema change.

Extracted values (rent, bond, dates) *are* recorded: the architecture requires a flag to be
explainable later from its inputs and confidences. Once names are redacted they are not
identifiers. `docs/PRIVACY.md` records that reasoning.
"""

import hashlib
import json
from datetime import date
from typing import Annotated, ClassVar, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.contracts import AuditEvent, AuditEventType, FieldName
from latch.db.models import AuditEventRow
from latch.db.session import transaction

MAX_STRING: Final = 64

Short = Annotated[str, StringConstraints(max_length=MAX_STRING)]
Confidence = Annotated[float, Field(ge=0, le=1)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FieldAudit(_Strict):
    value: Short | None
    confidence: Confidence
    agreement: Confidence | None
    found_in_text: bool | None
    source: Literal["model", "user"]


class ExtractionPayload(_Strict):
    model_id: Short
    prompt_version: Short
    fields: dict[FieldName, FieldAudit]


class GateAnswerAudit(_Strict):
    value: Short | None
    previous_confidence: Confidence | None


class GateAnswerPayload(_Strict):
    fields: dict[FieldName, GateAnswerAudit]


class RuleResultAudit(_Strict):
    rule_id: Short
    outcome: Short
    # What stages.py sends today is `reason`; the plan calls it `reason_code`. Both are
    # accepted so neither side has to move first.
    reason: Short | None = None
    reason_code: Short | None = None
    version: int | None = None
    enabled: bool | None = None
    anchor: Short | None = None
    anchor_date: date | None = None
    inputs: dict[Short, Short | None] | None = None
    computed: dict[Short, Short] | None = None


class DeterminationPayload(_Strict):
    rule_pack_sha: Short
    engine_version: Short
    classifier_model_id: Short | None
    results: list[RuleResultAudit]
    flag_ids: list[Short]


class ReportPayload(_Strict):
    locale: Short
    verdict: Short
    items: int = Field(ge=0)


class PurgePayload(_Strict):
    reason: Literal["retention", "user_request"]
    objects_deleted: int = Field(ge=0)


SCHEMAS: Final[dict[AuditEventType, type[_Strict]]] = {
    "extraction": ExtractionPayload,
    "gate_answer": GateAnswerPayload,
    "determination": DeterminationPayload,
    "report": ReportPayload,
    "purge": PurgePayload,
}


def _check_short(v: JsonValue, path: str) -> None:
    """Belt and braces under the schemas: no string anywhere longer than MAX_STRING."""
    if isinstance(v, str) and len(v) > MAX_STRING:
        raise ValueError(f"audit payload value too long at {path} ({len(v)} chars)")
    if isinstance(v, dict):
        for k, sub in v.items():
            _check_short(k, f"{path}.<key>")
            _check_short(sub, f"{path}.{k}")
    elif isinstance(v, list):
        for i, sub in enumerate(v):
            _check_short(sub, f"{path}[{i}]")


def validate_payload(event: AuditEvent) -> dict[str, JsonValue]:
    """The payload as it will be stored: validated against its event's schema, unknown keys
    rejected, and dumped back to JSON with only the keys the producer actually set."""
    model = SCHEMAS[event.event_type].model_validate(event.payload)
    payload: dict[str, JsonValue] = model.model_dump(mode="json", exclude_unset=True)
    _check_short(payload, "payload")
    return payload


def payload_sha256(payload: dict[str, JsonValue]) -> str:
    """sha256 of the canonical JSON (sorted keys, no whitespace)."""
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()


class SqlAuditSink:
    """Implements ports.AuditSink. Real from day 1."""

    IS_STUB: ClassVar[bool] = False

    def __init__(self, sm: async_sessionmaker[AsyncSession]) -> None:
        self._sm = sm

    async def record(self, event: AuditEvent) -> None:
        """Validate, then append one row. Raises `ValueError` (pydantic's ValidationError is
        one) on an unknown key, a wrong type or an over-long string, writing nothing."""
        payload = validate_payload(event)
        async with transaction(self._sm) as s:
            s.add(
                AuditEventRow(
                    event_type=event.event_type,
                    document_id=event.document_id,
                    job_id=event.job_id,
                    determination_id=event.determination_id,
                    contract_version=event.contract_version,
                    payload=payload,
                    payload_sha256=payload_sha256(payload),
                )
            )


__all__ = [
    "MAX_STRING",
    "SCHEMAS",
    "DeterminationPayload",
    "ExtractionPayload",
    "GateAnswerPayload",
    "PurgePayload",
    "ReportPayload",
    "SqlAuditSink",
    "payload_sha256",
    "validate_payload",
]
