"""P3 — the audit sink: strict schemas, short strings, stable sha, append-only table.

The "accepts what the producer sends" tests copy the payload shapes from
`latch/jobs/stages.py` and `latch/api/routes/jobs.py` as they are on 2026-10-03. If a
producer changes shape, these tests are where the schema change shows up first.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.contracts import AuditEvent, AuditEventType
from latch.db.audit import SqlAuditSink, payload_sha256, validate_payload
from latch.db.models import AuditEventRow
from latch.db.session import transaction

SM = async_sessionmaker[AsyncSession]
Payload = dict[str, Any]

FIELDS = ("rent_amount", "rent_period", "bond_amount", "agreement_date", "start_date", "end_date")


def _event(event_type: AuditEventType, payload: Payload) -> AuditEvent:
    return AuditEvent(event_type=event_type, document_id=uuid4(), payload=payload)


EXTRACTION: Payload = {
    "model_id": "claude-opus-5-5",
    "prompt_version": "extract_v1",
    "fields": {
        name: {
            "value": None,
            "confidence": 0.9,
            "agreement": 1.0,
            "found_in_text": True,
            "source": "model",
        }
        for name in FIELDS
    },
}
GATE_ANSWER: Payload = {
    "fields": {"bond_amount": {"value": "3500.00", "previous_confidence": 0.61}}
}
DETERMINATION: Payload = {
    "rule_pack_sha": "4e180b187bbd",
    "engine_version": "1.0.0",
    "classifier_model_id": None,
    "results": [{"rule_id": "vic.bond.maximum", "outcome": "compliant", "reason": "ok"}],
    "flag_ids": [],
}
REPORT: Payload = {"locale": "en", "verdict": "nothing_to_act_on", "items": 0}
PURGE: Payload = {"reason": "retention", "objects_deleted": 3}


class TestSchemas:
    @pytest.mark.parametrize(
        ("event_type", "payload"),
        [
            ("extraction", EXTRACTION),
            ("gate_answer", GATE_ANSWER),
            ("determination", DETERMINATION),
            ("report", REPORT),
            ("purge", PURGE),
        ],
    )
    def test_accepts_what_each_producer_sends_and_stores_it_unchanged(
        self,
        event_type: AuditEventType,
        payload: Payload,
    ) -> None:
        assert validate_payload(_event(event_type, payload)) == payload

    def test_the_richer_determination_result_from_the_plan_is_accepted(self) -> None:
        rich = {
            **DETERMINATION,
            "results": [
                {
                    "rule_id": "vic.bond.maximum",
                    "version": 2,
                    "enabled": False,
                    "anchor": "agreement_date",
                    "anchor_date": "2024-03-01",
                    "outcome": "compliant",
                    "reason_code": "ok",
                    "inputs": {"bond_amount": "3500.00"},
                    "computed": {"cap": "3500.00"},
                }
            ],
        }
        stored: Any = validate_payload(_event("determination", rich))
        assert stored["results"][0]["version"] == 2

    def test_an_unknown_key_is_rejected(self) -> None:
        """The privacy guarantee is that nothing can be written that isn't on the list."""
        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            validate_payload(_event("report", {**REPORT, "text": "Renter: Alex Example"}))

    def test_an_unknown_nested_key_is_rejected(self) -> None:
        bad = {
            "fields": {
                "bond_amount": {"value": "1.00", "previous_confidence": 0.5, "page_text": "x"}
            }
        }
        with pytest.raises(ValidationError):
            validate_payload(_event("gate_answer", bad))

    def test_a_field_that_is_not_one_of_the_six_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            validate_payload(
                _event(
                    "gate_answer",
                    {"fields": {"renter_name": {"value": "Alex", "previous_confidence": None}}},
                )
            )

    def test_a_65_char_string_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="at most 64 characters"):
            validate_payload(_event("report", {**REPORT, "verdict": "x" * 65}))

    def test_a_64_char_string_is_accepted(self) -> None:
        validate_payload(_event("report", {**REPORT, "verdict": "x" * 64}))

    def test_purge_reason_is_one_of_two(self) -> None:
        with pytest.raises(ValidationError):
            validate_payload(_event("purge", {"reason": "t", "objects_deleted": 0}))

    def test_payload_sha_is_stable_and_order_independent(self) -> None:
        a = payload_sha256({"locale": "en", "verdict": "v", "items": 1})
        b = payload_sha256({"items": 1, "verdict": "v", "locale": "en"})
        assert a == b
        assert a == payload_sha256({"items": 1, "verdict": "v", "locale": "en"})
        assert len(a) == 64


@pytest.mark.db
class TestTable:
    async def test_a_row_is_written_with_its_sha(self, clean_db: SM) -> None:
        event = _event("purge", PURGE)
        await SqlAuditSink(clean_db).record(event)
        async with transaction(clean_db) as s:
            row = (await s.execute(select(AuditEventRow))).scalar_one()
        assert row.document_id == event.document_id
        assert row.payload_sha256 == payload_sha256(PURGE)

    async def test_a_rejected_event_writes_nothing(self, clean_db: SM) -> None:
        with pytest.raises(ValidationError):
            await SqlAuditSink(clean_db).record(_event("report", {"text": "x" * 65}))
        async with transaction(clean_db) as s:
            assert (await s.execute(select(AuditEventRow))).first() is None

    async def test_update_raises(self, clean_db: SM) -> None:
        await SqlAuditSink(clean_db).record(_event("purge", PURGE))
        with pytest.raises(Exception, match="append-only"):
            async with transaction(clean_db) as s:
                await s.execute(update(AuditEventRow).values(event_type="report"))

    async def test_delete_raises(self, clean_db: SM) -> None:
        await SqlAuditSink(clean_db).record(_event("purge", PURGE))
        with pytest.raises(Exception, match="append-only"):
            async with transaction(clean_db) as s:
                await s.execute(text("DELETE FROM audit_events"))
