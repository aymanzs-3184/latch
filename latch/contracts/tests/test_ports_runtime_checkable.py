import inspect

import pytest

from latch.contracts import ports

PROTOCOLS = [
    obj
    for _, obj in inspect.getmembers(ports, inspect.isclass)
    if getattr(obj, "_is_protocol", False) and obj.__module__ == ports.__name__
]


def test_found_every_port():
    names = {p.__name__ for p in PROTOCOLS}
    assert names == {
        "ObjectStore",
        "TextLayerReader",
        "Redactor",
        "Extractor",
        "Segmenter",
        "ClauseClassifier",
        "RuleEngine",
        "CitationResolver",
        "ReportComposer",
        "AuditSink",
        "ClauseStore",
        "DeterminationStore",
        "Retriever",
    }


@pytest.mark.parametrize("proto", PROTOCOLS, ids=lambda p: p.__name__)
def test_protocol_is_runtime_checkable(proto: type):
    assert getattr(proto, "_is_runtime_protocol", False), f"{proto.__name__} not runtime_checkable"
    assert not isinstance(object(), proto)
