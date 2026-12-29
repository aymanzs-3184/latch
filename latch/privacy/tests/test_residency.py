"""D26 (APP 8): which model endpoints receive document-derived data, and the prod guard."""

from __future__ import annotations

import pytest
from pydantic import SecretStr

from latch.config import Settings
from latch.config.classifier import ClassifierSettings
from latch.config.extraction import ExtractionSettings
from latch.config.privacy import PrivacySettings
from latch.privacy.residency import ModelEndpoint, model_endpoints, residency_problems

KEY = SecretStr("sk-test")


def settings(**parts: object) -> Settings:
    return Settings().model_copy(update=parts)


def live(**kw: object) -> ExtractionSettings:
    return ExtractionSettings(mode="live", api_key=KEY, **kw)


FORBID = PrivacySettings(overseas_model_processing="forbidden")


@pytest.mark.parametrize("mode", ["stub", "replay"])
def test_offline_modes_send_nothing(mode: str) -> None:
    s = settings(extraction=ExtractionSettings(mode=mode), privacy=FORBID)
    assert model_endpoints(s) == []
    assert residency_problems(s) == []


def test_live_extraction_and_llm_classifier_are_listed() -> None:
    s = settings(extraction=live(), classifier=ClassifierSettings(mode="llm"))
    assert model_endpoints(s) == [
        ModelEndpoint("extraction", "api.openai.com"),
        ModelEndpoint("classifier", "api.openai.com"),
    ]


def test_claude_cli_counts_as_anthropic() -> None:
    s = settings(extraction=ExtractionSettings(mode="record", provider="claude-cli"))
    assert model_endpoints(s) == [ModelEndpoint("extraction", "api.anthropic.com")]


def test_an_offline_llm_classifier_sends_nothing() -> None:
    s = settings(classifier=ClassifierSettings(mode="llm", llm_offline=True, llm_api_key=KEY))
    assert model_endpoints(s) == []


def test_disclosed_policy_allows_overseas_endpoints() -> None:
    assert residency_problems(settings(extraction=live())) == []


def test_forbidden_policy_needs_every_host_listed() -> None:
    s = settings(extraction=live(), privacy=FORBID)
    [problem] = residency_problems(s)
    assert "api.openai.com" in problem
    au = "bedrock-runtime.ap-southeast-2.amazonaws.com"
    ok = settings(
        extraction=live(base_url=f"https://{au}/v1"),
        privacy=PrivacySettings(overseas_model_processing="forbidden", in_region_model_hosts=(au,)),
    )
    assert residency_problems(ok) == []
