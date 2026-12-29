"""Composition root — written once in Phase 0, frozen afterwards.

Phase 1 owners never edit this file: they change what their factory returns. Tests and the
evaluation harness build their own Deps with overrides:
`dataclasses.replace(deps, extractor=replay_extractor)`.
"""

from __future__ import annotations

from dataclasses import dataclass, fields

from latch import api, classifier, extraction, legal, privacy, report, retrieval, rules
from latch.config import Settings
from latch.contracts import ports
from latch.db.session import make_sessionmaker
from latch.privacy.residency import residency_problems


@dataclass(frozen=True, slots=True)
class Deps:
    store: ports.ObjectStore
    text_layer: ports.TextLayerReader
    redactor: ports.Redactor
    extractor: ports.Extractor
    segmenter: ports.Segmenter
    classifier: ports.ClauseClassifier
    engine: ports.RuleEngine
    citations: ports.CitationResolver
    composer: ports.ReportComposer
    audit: ports.AuditSink
    clause_store: ports.ClauseStore
    determination_store: ports.DeterminationStore
    # None while retrieval is disabled (the default: not in the MVP, retrieval.md). Not the
    # stub, so a deliberately-off retriever never trips the prod stub check below.
    retriever: ports.Retriever | None = None


def stub_names(deps: Deps) -> list[str]:
    """Names of the wired components that are still Phase 0 stubs."""
    return [f.name for f in fields(deps) if getattr(getattr(deps, f.name), "IS_STUB", False)]


def build_deps(s: Settings) -> Deps:
    sm = make_sessionmaker(s)
    citations = legal.build_citation_resolver(s)
    deps = Deps(
        store=api.build_object_store(s),
        text_layer=extraction.build_text_layer(s),
        redactor=privacy.build_redactor(s),
        extractor=extraction.build_extractor(s),
        segmenter=extraction.build_segmenter(s),
        classifier=classifier.build_classifier(s),
        engine=rules.build_engine(s),
        citations=citations,
        composer=report.build_composer(s, citations),
        audit=privacy.build_audit_sink(s, sm),
        clause_store=classifier.build_clause_store(sm),
        determination_store=rules.build_determination_store(sm),
        retriever=retrieval.build_retriever(s) if s.retrieval.enabled else None,
    )
    stubs = stub_names(deps)
    if s.core.env == "prod" and stubs:
        raise RuntimeError(f"refusing to start in prod with stubs: {stubs}")
    residency = residency_problems(s)
    if s.core.env == "prod" and residency:  # D26: model processing outside the declared region
        raise RuntimeError(f"refusing to start in prod: {residency}")
    return deps
