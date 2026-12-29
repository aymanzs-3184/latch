import os
from collections.abc import Iterator

import pytest
from pydantic import SecretStr, ValidationError

from latch.config import Settings, get_settings
from latch.config.core import CoreSettings
from latch.config.extraction import ExtractionSettings


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Iterator[None]:
    monkeypatch.chdir(tmp_path)  # no stray .env
    for k in list(os.environ):
        if k.startswith("LATCH_"):
            monkeypatch.delenv(k)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_defaults_load_with_no_env():
    s = Settings()
    assert s.core.env == "dev"
    assert s.extraction.mode == "stub"
    assert s.extraction.confidence_threshold == 0.85
    assert s.rules.mode == "real"


def test_nested_env_override(monkeypatch):
    monkeypatch.setenv("LATCH_EXTRACTION__SAMPLES", "5")
    monkeypatch.setenv("LATCH_CORE__ENV", "test")
    s = Settings()
    assert s.extraction.samples == 5
    assert s.core.env == "test"


def test_get_settings_is_cached(monkeypatch):
    assert get_settings() is get_settings()


def test_settings_are_frozen():
    s = Settings()
    with pytest.raises(ValidationError):
        s.core = CoreSettings(env="prod")  # type: ignore[misc]
    with pytest.raises(ValidationError):
        s.core.env = "prod"  # type: ignore[misc]


def test_explicit_construction():
    s = Settings(core=CoreSettings(env="test"), extraction=ExtractionSettings(samples=1))
    assert s.core.env == "test"
    assert s.extraction.samples == 1


def test_secrets_never_in_repr():
    s = Settings(
        core=CoreSettings(object_store_secret=SecretStr("hunter2-secret")),
        extraction=ExtractionSettings(api_key=SecretStr("sk-very-secret")),
    )
    assert "hunter2-secret" not in repr(s)
    assert "sk-very-secret" not in repr(s)
    assert "hunter2-secret" not in str(s)


def test_tests_never_read_a_dotenv(tmp_path, monkeypatch):
    """latch.testing.db switches .env off for the whole run: a live local .env must not leak."""
    (tmp_path / ".env").write_text("LATCH_EXTRACTION__MODE=live\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert Settings().extraction.mode == "stub"
    assert Settings(_env_file=".env").extraction.mode == "live"  # explicit still wins
