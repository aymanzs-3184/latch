from latch.db.base import PARTITIONS, Base
from latch.db.models import AuditEventRow

EXPECTED = {
    "core": {
        "cases",
        "documents",
        "document_pages",
        "extractions",
        "jobs",
        "audit_events",
        "determinations",
        "rule_results",
        "flags",
        "report_cache",
    },
    "legal": {"act_versions", "act_sections", "section_intervals", "legal_chunks"},
    "clauses": {"clauses", "clause_labels"},
    "evaluation": {"eval_runs", "eval_cases"},
}


def test_every_table_is_tagged_with_a_partition():
    got: dict[str, set[str]] = {p: set() for p in PARTITIONS}
    for t in Base.metadata.tables.values():
        got[t.info["partition"]].add(t.name)
    assert got == EXPECTED


def test_cross_partition_fks_only_to_documents_or_cases():
    for t in Base.metadata.tables.values():
        for fk in t.foreign_keys:
            target = fk.column.table
            if target.info["partition"] != t.info["partition"]:
                assert target.name in {"documents", "cases"}, (t.name, target.name)


def test_audit_events_has_no_fk_to_documents():
    # Purging a document must never cascade into its audit trail.
    assert not AuditEventRow.__table__.foreign_keys
