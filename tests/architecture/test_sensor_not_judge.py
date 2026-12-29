"""The one architectural rule: the model is a sensor, not a judge.

Only the rule engine may produce BREACH. Enforced twice — by the contract validator and by
a CHECK constraint in the database — and both are tested here.
(Pipeline-level check with a fake all-review classifier: T2, docs/plans/tests.md.)
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from latch.contracts import ClauseId, Flag, Outcome, Severity


def test_contract_rejects_classifier_breach():
    with pytest.raises(ValidationError):
        Flag(
            flag_id="clause:c0001",
            origin="classifier",
            outcome=Outcome.BREACH,
            severity=Severity.HIGH,
            clause_id=ClauseId("c0001"),
            message_key="clause.fees.review",
        )


@pytest.mark.db
async def test_database_rejects_classifier_breach(clean_db):
    ids = {"case": uuid4(), "doc": uuid4(), "job": uuid4(), "det": uuid4()}
    async with clean_db() as s, s.begin():
        await s.execute(
            text("INSERT INTO cases (id, token_hash) VALUES (:case, :h)"),
            {"case": ids["case"], "h": b"\x00" * 32},
        )
        await s.execute(
            text(
                "INSERT INTO documents (id, case_id, raw_key, content_type, size_bytes, status,"
                " purge_derived_after) VALUES (:doc, :case, 'k', 'application/pdf', 1,"
                " 'uploaded', :t)"
            ),
            {"doc": ids["doc"], "case": ids["case"], "t": datetime.now(UTC)},
        )
        await s.execute(
            text(
                "INSERT INTO jobs (id, document_id, kind, status, stage, attempts, input)"
                " VALUES (:job, :doc, 'check', 'running', 'rules', 1, '{}')"
            ),
            {"job": ids["job"], "doc": ids["doc"]},
        )
        await s.execute(
            text(
                "INSERT INTO determinations (id, job_id, document_id, mode, rule_pack_sha,"
                " engine_version, contract_version, payload)"
                " VALUES (:det, :job, :doc, 'production', 'x', 'x', 'x', '{}')"
            ),
            {"det": ids["det"], "job": ids["job"], "doc": ids["doc"]},
        )
    with pytest.raises(IntegrityError, match="classifier_never_breach"):
        async with clean_db() as s, s.begin():
            await s.execute(
                text(
                    "INSERT INTO flags (determination_id, flag_id, origin, outcome, severity)"
                    " VALUES (:det, 'clause:c0001', 'classifier', 'breach', 'high')"
                ),
                {"det": ids["det"]},
            )


@pytest.mark.db
async def test_audit_events_are_append_only(clean_db):
    async with clean_db() as s, s.begin():
        await s.execute(
            text(
                "INSERT INTO audit_events (event_type, document_id, contract_version, payload,"
                " payload_sha256) VALUES ('purge', :d, '1.0.0', '{}', 'x')"
            ),
            {"d": uuid4()},
        )
    for stmt in ("UPDATE audit_events SET event_type='x'", "DELETE FROM audit_events"):
        with pytest.raises(Exception, match="append-only"):
            async with clean_db() as s, s.begin():
                await s.execute(text(stmt))
