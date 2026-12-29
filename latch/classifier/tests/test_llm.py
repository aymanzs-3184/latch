"""LLM classifier with a fake chat client: parsing, cassettes, fallback, factory."""

import json
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest

from latch import classifier
from latch.classifier.llm import PROMPT, SCHEMA, LlmClassifier
from latch.config import Settings
from latch.config.classifier import ClassifierSettings
from latch.contracts import Clause, ClauseCategory, ClauseLabel, ConcernCode, Risk

DOC = UUID(int=1)


def _clauses() -> list[Clause]:
    texts = ["A letting fee of 2 weeks rent applies.", "Smoking is not permitted inside."]
    return [
        Clause(clause_id=f"c{i}", document_id=DOC, ordinal=i, text=text)
        for i, text in enumerate(texts)
    ]


def _reply(labels: list[dict[str, str]], finish: str = "stop") -> dict[str, Any]:
    return {
        "choices": [
            {"finish_reason": finish, "message": {"content": json.dumps({"labels": labels})}}
        ],
        "usage": {"prompt_tokens": 500, "completion_tokens": 40},
    }


GOOD = [
    {"id": "c0", "category": "break_lease", "risk": "review"},
    {"id": "c1", "category": "other", "risk": "ok"},
]


class FakeChat:
    def __init__(self, reply: dict[str, Any] | Exception) -> None:
        self.reply = reply
        self.bodies: list[dict[str, Any]] = []

    def post(self, body: dict[str, Any]) -> dict[str, Any]:
        self.bodies.append(body)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_labels_come_from_the_model_in_input_order(tmp_path: Path) -> None:
    chat = FakeChat(_reply(GOOD))
    labels = LlmClassifier(chat, model="gpt-test", cassette_dir=tmp_path).classify(_clauses())
    assert [(lb.clause_id, lb.category, lb.risk) for lb in labels] == [
        ("c0", ClauseCategory.BREAK_LEASE, Risk.REVIEW),
        ("c1", ClauseCategory.OTHER, Risk.OK),
    ]
    for label in labels:
        ClauseLabel.model_validate(label.model_dump())
        assert label.model_id == "llm-gpt-test@classify_v2"


def test_a_review_label_keeps_the_models_concern(tmp_path: Path) -> None:
    answer = [
        {"id": "c0", "category": "fees", "risk": "review", "concern": "advance_rent"},
        {"id": "c1", "category": "other", "risk": "ok", "concern": "none"},
    ]
    labels = LlmClassifier(FakeChat(_reply(answer)), model="gpt-test", cassette_dir=tmp_path)
    assert [lb.concern for lb in labels.classify(_clauses())] == [ConcernCode.ADVANCE_RENT, None]


@pytest.mark.parametrize(
    ("risk", "concern"),
    [
        ("review", "none"),  # worth asking, no specific reason
        ("review", "landlord_is_mean"),  # outside the list
        ("review", None),  # missing (e.g. an answer from an older schema)
        ("ok", "advance_rent"),  # a concern only belongs on a review label
    ],
)
def test_an_unusable_concern_becomes_none_but_keeps_the_label(
    tmp_path: Path, risk: str, concern: str | None
) -> None:
    first = {"id": "c0", "category": "fees", "risk": risk}
    if concern is not None:
        first["concern"] = concern
    answer = [first, {"id": "c1", "category": "other", "risk": "ok", "concern": "none"}]
    clf = LlmClassifier(FakeChat(_reply(answer)), model="gpt-test", cassette_dir=tmp_path)
    label = clf.classify(_clauses())[0]
    assert label.model_id.startswith("llm-")  # not the keyword fallback
    assert (label.risk.value, label.concern) == (risk, None)


def test_the_schema_offers_every_concern_and_none() -> None:
    item = SCHEMA["properties"]["labels"]["items"]
    assert "concern" in item["required"]
    assert item["properties"]["concern"]["enum"] == [*(c.value for c in ConcernCode), "none"]
    for code in ConcernCode:  # every code is explained to the model
        assert f"- {code.value}:" in PROMPT


def test_one_call_per_lease_with_the_sensor_prompt(tmp_path: Path) -> None:
    chat = FakeChat(_reply(GOOD))
    LlmClassifier(chat, model="gpt-test", cassette_dir=tmp_path).classify(_clauses())
    [body] = chat.bodies
    assert body["messages"][0]["content"] == PROMPT
    assert "Never say whether a clause is legal" in PROMPT
    assert body["response_format"]["json_schema"]["strict"] is True


def test_an_answer_is_saved_and_replayed_offline(tmp_path: Path) -> None:
    LlmClassifier(FakeChat(_reply(GOOD)), model="gpt-test", cassette_dir=tmp_path).classify(
        _clauses()
    )
    offline = LlmClassifier(None, model="gpt-test", cassette_dir=tmp_path, offline=True)
    assert offline.classify(_clauses())[0].model_id.startswith("llm-")
    assert len(list(tmp_path.glob("*.json"))) == 1


@pytest.mark.parametrize(
    "reply",
    [
        httpx.ConnectError("down"),
        _reply(GOOD[:1]),  # a clause missing from the answer
        _reply(GOOD, finish="length"),  # truncated
    ],
)
def test_failures_fall_back_to_keywords(reply: dict[str, Any] | Exception, tmp_path: Path) -> None:
    labels = LlmClassifier(FakeChat(reply), model="gpt-test", cassette_dir=tmp_path).classify(
        _clauses()
    )
    assert all(lb.model_id.startswith("keywords-") for lb in labels)


def test_offline_without_a_cassette_falls_back(tmp_path: Path) -> None:
    labels = LlmClassifier(None, model="gpt-test", cassette_dir=tmp_path, offline=True).classify(
        _clauses()
    )
    assert all(lb.model_id.startswith("keywords-") for lb in labels)


def test_factory_builds_offline_llm_without_a_key(tmp_path: Path) -> None:
    settings = Settings(
        classifier=ClassifierSettings(
            mode="llm", llm_model="gpt-test", llm_offline=True, llm_cassette_dir=tmp_path
        )
    )
    built = classifier.build_classifier(settings)
    assert isinstance(built, LlmClassifier) and built.client is None and built.IS_STUB is False


def test_a_model_id_is_required() -> None:
    with pytest.raises(ValueError, match="pinned model id"):
        LlmClassifier(None, model="")
