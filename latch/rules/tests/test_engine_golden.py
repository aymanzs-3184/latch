"""Golden cases: every case in tests/golden/<rule_id>.yaml, run against the test pack.

The test pack (tests/fixtures/pack/) is hand-written and only exercises engine mechanics.
Boundary cases for the real pack live in golden/generated/ and belong to rulegen/.
"""

from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import yaml

from latch.contracts import Fact, FieldName, Outcome, RuleId, Timeline, parse_fact
from latch.rules.engine import Engine
from latch.rules.loader import load_pack

HERE = Path(__file__).parent
PACK_DIR = HERE / "fixtures" / "pack"
GOLDEN_DIR = HERE / "golden"
DOC = UUID("00000000-0000-0000-0000-000000000001")


def _cases() -> list[Any]:
    """One pytest param per case, named <rule_id>::<case name>."""
    params = []
    for path in sorted(GOLDEN_DIR.glob("*.yaml")):
        rule_id = path.name.removesuffix(".yaml")
        for case in yaml.safe_load(path.read_text(encoding="utf-8")):
            params.append(pytest.param(rule_id, case, id=f"{rule_id}::{case['name']}"))
    return params


@pytest.fixture(scope="module")
def engine() -> Engine:
    return Engine(load_pack(PACK_DIR, env="test"))


def test_every_pack_rule_has_golden_cases():
    golden = {p.name.removesuffix(".yaml") for p in GOLDEN_DIR.glob("*.yaml")}
    in_pack = {p.name.split(".v")[0] for p in PACK_DIR.glob("*.yaml")}
    assert golden == in_pack


@pytest.mark.parametrize(("rule_id", "case"), _cases())
def test_golden(engine: Engine, rule_id: str, case: dict[str, Any]) -> None:
    # Timeline fields the contract doesn't have yet (bond_lodged_date before 1.1.0).
    unknown = set(case["timeline"]) - set(Timeline.model_fields)
    if unknown:
        pytest.skip(f"Timeline has no {sorted(unknown)} yet (contract change pending)")

    facts: dict[str, Fact] = {
        name: parse_fact(FieldName(name), str(value))
        for name, value in case.get("facts", {}).items()
    }
    timeline = Timeline.model_validate(case["timeline"])
    d = engine.determine(DOC, facts, timeline, [], mode=case.get("mode", "evaluation"))

    (result,) = [r for r in d.results if r.rule_id == RuleId(rule_id)]
    expect = case["expect"]

    assert result.outcome is Outcome(expect["outcome"])
    if "reason_code" in expect:
        assert result.reason_code == expect["reason_code"]
    if "rule_version" in expect:
        assert result.rule_version == expect["rule_version"]
    # computed / params: check the keys the case lists (others may be there too).
    for key, want in expect.get("computed", {}).items():
        assert result.computed[key] == want, f"computed.{key}"
    for key, want in expect.get("params", {}).items():
        assert result.params[key] == want, f"params.{key}"
    if "flagged" in expect:
        flagged = any(f.rule_id == result.rule_id for f in d.flags)
        assert flagged is expect["flagged"]
