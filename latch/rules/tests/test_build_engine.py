"""build_engine in "real" mode: the engine over a YAML pack, checked against the port."""

from pathlib import Path
from uuid import uuid4

import pytest

from latch import rules
from latch.config import Settings
from latch.config.rules import RulesSettings
from latch.contracts import FIXTURES_DIR, LeaseExtraction, Timeline
from latch.contracts.ports import RuleEngine
from latch.rules.loader import PackError
from latch.rules.tests.factories import bond_rule, verified_rule, write_rule

TEST_PACK = Path(__file__).parent / "fixtures" / "pack"
TIMELINE = Timeline.model_validate_json((FIXTURES_DIR / "timeline.json").read_text())


def real(pack_dir: Path, **rules_settings: object) -> Settings:
    return Settings(rules=RulesSettings(mode="real", pack_dir=pack_dir, **rules_settings))


def test_real_engine_satisfies_the_port():
    engine = rules.build_engine(real(TEST_PACK))
    assert isinstance(engine, RuleEngine)
    assert not getattr(engine, "IS_STUB", False)  # wiring.py lets it start in prod

    x = LeaseExtraction.model_validate_json((FIXTURES_DIR / "extraction_ok.json").read_text())
    doc_id = uuid4()
    d = engine.determine(doc_id, x.facts(0.85), TIMELINE, [], mode="production")
    assert d.document_id == doc_id
    assert d.rule_pack_sha == engine.rule_pack_sha
    assert {r.rule_id for r in d.results} == {
        "vic.bond.lodgement",
        "vic.bond.maximum",
        "vic.rent_increase.frequency",
        "vic.rent_increase.notice_period",
    }


def test_default_is_the_real_engine_over_the_shipped_pack():
    # RulesSettings() rather than Settings(): a developer's .env may still say "stub".
    engine = rules.build_engine(Settings(rules=RulesSettings()))
    assert not getattr(engine, "IS_STUB", False)
    assert engine.rule_pack_sha != "stub"


def test_stub_mode_still_available():
    engine = rules.build_engine(Settings(rules=RulesSettings(mode="stub")))
    assert getattr(engine, "IS_STUB", False)


def test_bad_pack_fails_at_startup(tmp_path):
    write_rule(tmp_path, bond_rule(breach_when="bond_amount > nope"))
    with pytest.raises(PackError):
        rules.build_engine(real(tmp_path))


def test_require_certified_setting_reaches_the_loader(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # evidence paths are relative to the repo root (cwd)
    write_rule(tmp_path, verified_rule(tmp_path))
    settings = real(tmp_path, require_certified=True)
    rules.build_engine(settings)  # env is dev by default: fine
    prod = settings.model_copy(update={"core": settings.core.model_copy(update={"env": "prod"})})
    with pytest.raises(PackError, match="certified_by"):
        rules.build_engine(prod)
