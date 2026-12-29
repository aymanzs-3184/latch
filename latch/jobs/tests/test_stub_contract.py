"""Wiring + pure logic. The pipeline itself is exercised end to end by
tests/integration/test_e2e_stub.py."""

from dataclasses import fields
from datetime import date

import pytest

from latch.config import Settings
from latch.config.core import CoreSettings
from latch.contracts import FIXTURES_DIR, FieldName, LeaseExtraction, TimelineInput, ports
from latch.jobs import errors, logic
from latch.jobs.wiring import Deps, build_deps, stub_names

PORT_OF = {
    "store": ports.ObjectStore,
    "text_layer": ports.TextLayerReader,
    "redactor": ports.Redactor,
    "extractor": ports.Extractor,
    "segmenter": ports.Segmenter,
    "classifier": ports.ClauseClassifier,
    "engine": ports.RuleEngine,
    "citations": ports.CitationResolver,
    "composer": ports.ReportComposer,
    "audit": ports.AuditSink,
    "clause_store": ports.ClauseStore,
    "determination_store": ports.DeterminationStore,
}
# Optional ports: None while their feature is switched off (retrieval: I-017).
OPTIONAL_PORT_OF = {"retriever": ports.Retriever}


def _x(name: str) -> LeaseExtraction:
    return LeaseExtraction.model_validate_json((FIXTURES_DIR / name).read_text(encoding="utf-8"))


def test_build_deps_satisfies_every_port():
    deps = build_deps(Settings())
    assert {f.name for f in fields(Deps)} == set(PORT_OF) | set(OPTIONAL_PORT_OF)
    for name, port in PORT_OF.items():
        assert isinstance(getattr(deps, name), port), name
    for name, port in OPTIONAL_PORT_OF.items():
        value = getattr(deps, name)
        assert value is None or isinstance(value, port), name


def test_wiring_refuses_stubs_in_prod():
    with pytest.raises(RuntimeError, match="refusing to start in prod with stubs"):
        build_deps(Settings(core=CoreSettings(env="prod")))


def test_stub_names_lists_phase0_stubs():
    names = stub_names(build_deps(Settings()))
    assert "extractor" in names
    assert "audit" not in names  # real from day 1


def test_gate_fields_ok_and_needs_input():
    assert logic.gate_fields(_x("extraction_ok.json"), 0.85) == []
    assert logic.gate_fields(_x("extraction_needs_input.json"), 0.85) == [FieldName.BOND_AMOUNT]


def test_gate_requires_agreement_date_even_when_confidently_absent():
    x = _x("extraction_ok.json")
    fields_ = dict(x.fields)
    fields_[FieldName.AGREEMENT_DATE] = fields_[FieldName.AGREEMENT_DATE].model_copy(
        update={"value": None}
    )
    x = x.model_copy(update={"fields": fields_})
    assert logic.gate_fields(x, 0.85) == [FieldName.AGREEMENT_DATE]


def test_build_timeline():
    t = logic.build_timeline(
        _x("extraction_ok.json"),
        0.85,
        TimelineInput(notice_date=date(2024, 5, 1)),
        date(2024, 6, 1),
    )
    assert t.agreement_date == date(2024, 3, 1)
    assert t.notice_date == date(2024, 5, 1)


def test_error_classification():
    class NotALease(Exception):
        pass

    assert errors.classify(NotALease()) == ("permanent", "not_a_lease")
    assert errors.classify(errors.Permanent("x")) == ("permanent", "x")
    assert errors.classify(ValueError())[0] == "transient"


def _with(x: LeaseExtraction, **values: str) -> LeaseExtraction:
    """The extraction with these lease-fact values read confidently from the lease."""
    fields_ = dict(x.fields)
    for name, value in values.items():
        fields_[FieldName(name)] = fields_[FieldName(name)].model_copy(
            update={"value": value, "confidence": 1.0}
        )
    return x.model_copy(update={"fields": fields_})


def test_build_timeline_uses_dates_the_lease_prints():
    x = _with(
        _x("extraction_ok.json"),
        bond_paid_date="2024-02-25",
        bond_lodged_date="2024-04-18",
        notice_date="2024-04-01",
    )
    t = logic.build_timeline(x, 0.85, TimelineInput(), date(2024, 6, 1))
    assert (t.bond_paid_date, t.bond_lodged_date) == (date(2024, 2, 25), date(2024, 4, 18))
    assert t.notice_date == date(2024, 4, 1)
    assert t.increase_effective_date is None


def test_build_timeline_prefers_the_date_the_student_typed():
    x = _with(_x("extraction_ok.json"), bond_paid_date="2024-02-25")
    t = logic.build_timeline(
        x, 0.85, TimelineInput(bond_paid_date=date(2024, 2, 20)), date(2024, 6, 1)
    )
    assert t.bond_paid_date == date(2024, 2, 20)


def test_build_timeline_ignores_a_printed_date_below_the_gate():
    x = _with(_x("extraction_ok.json"), notice_date="2024-04-01")
    fields_ = dict(x.fields)
    fields_[FieldName.NOTICE_DATE] = fields_[FieldName.NOTICE_DATE].model_copy(
        update={"confidence": 0.66}
    )
    x = x.model_copy(update={"fields": fields_})
    assert logic.build_timeline(x, 0.85, TimelineInput(), date(2024, 6, 1)).notice_date is None
