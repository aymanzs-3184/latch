"""The committed pack and the report agree, and the COVID-19 window is covered by exactly one rule.

- Every rule in `latch/rules/pack/` has English copy for every outcome it can produce, and a
  scope line (`latch.rules.messages.required_message_keys`, plus `rule.<id>.scope`).
- Every `{placeholder}` in that copy is a param each enabled version declares; the engine
  only passes declared params, so any other name crashes the report.
- From 29 March 2020 to 27 March 2021 (RTA Part 16, D21) the s 44 rules have no version in force
  and `vic.rent_increase.covid_suspension` does: a notice dated in the window breaches s 539(2)
  and is `not_assessed` by the other two (IMPLEMENTATION_PHASES P2 "Done when").
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from uuid import UUID

import pytest

from latch.contracts import Outcome, RuleId, Timeline
from latch.report.compose import load_locale
from latch.report.fmt import PLACEHOLDER
from latch.rules.engine import Engine
from latch.rules.loader import RulePack, load_pack
from latch.rules.messages import RULE_OUTCOMES, required_message_keys, rule_message_key

ROOT = Path(__file__).resolve().parents[2]
PACK_DIR = ROOT / "latch" / "rules" / "pack"
COVID = RuleId("vic.rent_increase.covid_suspension")
S44_RULES = (RuleId("vic.rent_increase.notice_period"), RuleId("vic.rent_increase.frequency"))
DOC = UUID("00000000-0000-4000-8000-0000000000c9")


@pytest.fixture(scope="module")
def pack() -> RulePack:
    if not PACK_DIR.is_dir() or not list(PACK_DIR.glob("*.yaml")):
        pytest.skip("no rule pack to check; run `python -m rulegen all`")
    return load_pack(PACK_DIR, env="prod", evidence_root=ROOT)


def test_every_rule_in_the_pack_has_english_copy(pack: RulePack) -> None:
    """`required_message_keys` names each message (rule.<id>.breach); the copy is its parts."""
    en = load_locale("en")
    wanted = {
        f"{key}.{part}"
        for key in required_message_keys(pack)
        for part in ("title", "body", "next_action")
    } | {f"rule.{rule_id}.scope" for rule_id in pack.rules}
    assert not sorted(wanted - set(en)), sorted(wanted - set(en))


def test_every_placeholder_in_rule_copy_is_a_declared_param(pack: RulePack) -> None:
    """2026-10-22: `{rental_provider}` in the not_lodged copy was never a param (KeyError)."""
    en = load_locale("en")
    unknown = []
    for rule_id, versions in pack.rules.items():
        for rule in versions:
            if not rule.spec.enabled:
                continue
            for outcome in RULE_OUTCOMES:
                key = rule_message_key(rule_id, outcome)
                for part in ("title", "body", "next_action"):
                    for match in PLACEHOLDER.finditer(en.get(f"{key}.{part}", "")):
                        if match.group(1) not in rule.spec.params:
                            unknown.append(f"{key}.{part} v{rule.spec.version}: {match.group(1)}")
    assert not unknown, unknown


def _determine(pack: RulePack, notice: date) -> dict[str, tuple[Outcome, str]]:
    timeline = Timeline(
        agreement_date=date(2019, 1, 10),
        assessment_date=date(2026, 9, 28),
        notice_date=notice,
        increase_effective_date=date(2020, 9, 1),
    )
    d = Engine(pack).determine(DOC, {}, timeline, [], mode="production")
    return {r.rule_id: (r.outcome, r.reason_code) for r in d.results}


def test_a_notice_inside_the_window_breaches_only_the_covid_rule(pack: RulePack) -> None:
    results = _determine(pack, date(2020, 6, 1))
    assert results[COVID] == (Outcome.BREACH, "breach")
    for rule_id in S44_RULES:
        assert results[rule_id] == (Outcome.NOT_ASSESSED, "no_version_in_force"), rule_id


@pytest.mark.parametrize(
    ("notice", "covid"),
    [
        (date(2020, 3, 29), Outcome.BREACH),  # first day: s 535's backdated start
        (date(2021, 3, 27), Outcome.BREACH),  # last day before s 615's repeal
        (date(2020, 3, 28), Outcome.NOT_ASSESSED),
        (date(2021, 3, 28), Outcome.NOT_ASSESSED),
    ],
)
def test_the_covid_rule_is_in_force_exactly_over_the_window(
    pack: RulePack, notice: date, covid: Outcome
) -> None:
    assert _determine(pack, notice)[COVID][0] is covid


def test_the_covid_rule_and_the_s44_rules_never_overlap(pack: RulePack) -> None:
    covid = [(v.spec.effective_from, v.spec.effective_to) for v in pack.rules[COVID]]
    for rule_id in S44_RULES:
        for v in pack.rules[rule_id]:
            for start, end in covid:
                assert end is not None
                ends = v.spec.effective_to or date.max
                assert ends <= start or v.spec.effective_from >= end, (rule_id, v.spec.version)
