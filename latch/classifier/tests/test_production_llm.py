"""Production fallback must handle unusable model/cassette data, not just outages."""

import json

import pytest

from latch.classifier.llm import LlmClassifier
from latch.classifier.tests.test_llm import GOOD, FakeChat, _clauses


@pytest.mark.parametrize(
    "answer",
    [
        {"labels": None},
        {"labels": "wrong"},
        {"labels": [None]},
        {"labels": [*GOOD, GOOD[0]]},
        {"labels": [*GOOD, {"id": "unknown", "category": "bond", "risk": "ok"}]},
    ],
)
def test_unusable_label_collections_fall_back(answer):
    response = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}]}
    labels = LlmClassifier(FakeChat(response), model="test").classify(_clauses())
    assert all(lb.model_id.startswith("keywords-") for lb in labels)


def test_corrupt_cassette_falls_back(tmp_path):
    clf = LlmClassifier(None, model="test", cassette_dir=tmp_path, offline=True)
    path = clf._cassette_path(_clauses())
    assert path is not None
    path.write_text("not json", "utf-8")
    assert all(lb.model_id.startswith("keywords-") for lb in clf.classify(_clauses()))
