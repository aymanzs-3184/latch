"""P2.1 — parameter-less rules (`targets.yaml` `params: {}`) and the in-force window.

A rule whose provision IS the test (RTA s 539(2): no notice of a rent increase may be given)
has no value for a model to read. Neither route reads it, compile builds its versions from
discovery and its grounded in-force window, the value checks are `not_applicable`, and the gate
is V8 + V12 + V14 over the interval (`CheckSet.rule_verified`).
"""

from __future__ import annotations

import dataclasses
from datetime import date
from pathlib import Path
from uuid import UUID

import pytest
import yaml

from latch.contracts import Outcome, Timeline
from latch.rules.engine import Engine
from latch.rules.loader import load_pack
from latch.rules.schema import RuleSpec
from rulegen import independent, resolutions
from rulegen.compile import (
    NO_READING_MODEL,
    PackFeedback,
    apply_in_force,
    build_versions,
    decide_enabled,
    environment,
    no_reading,
    rule_status,
    write_version,
)
from rulegen.discover import RuleTargetSpec, Seed, Target, load_targets
from rulegen.intervals import Boundary, Interval
from rulegen.pipeline import Pipeline
from rulegen.resolutions import Grounding, InForce, Resolutions
from rulegen.tests.conftest import ACT, FakeCorpus, build_corpus, section
from rulegen.verify import REQUIRED_FOR_VERIFIED, CheckResult, CheckSet, dates
from rulegen.verify.committed import stated_dates

RULE = "vic.rent_increase.covid_suspension"
WINDOW_START, WINDOW_END = date(2020, 3, 29), date(2021, 3, 28)


def _window() -> InForce:
    return InForce(
        start=WINDOW_START,
        end=WINDOW_END,
        groundings=(
            Grounding(
                ACT, "535", "001", "taken always to have had effect on and after 29 March 2020"
            ),
            Grounding(ACT, "615", "001", "This Part is repealed on- (a) 28 March 2021"),
        ),
        principle="s 535 backdates Part 16",
        reason="test",
    )


def _spec(window: InForce | None = None) -> RuleTargetSpec:
    return RuleTargetSpec(
        rule_id=RULE,
        seeds=(Seed(ACT, "539"),),
        params=(),
        template="templates/vic.rent_increase.covid_suspension.yaml.j2",
        resolutions=Resolutions(in_force=window or _window(), resolved_by="tester"),
    )


def _iv(start: str, end: str | None, *, source: bool = True, label: str = "001") -> Interval:
    targets = (
        (
            Target(
                act_id=ACT, section_id="539", version_label=label, text_sha="c" * 64, via=("seed",)
            ),
        )
        if source
        else ()
    )
    return Interval(
        rule_id=RULE,
        interval_id=f"{RULE}@{start}",
        start=date.fromisoformat(start),
        end=date.fromisoformat(end) if end else None,
        targets=targets,
        boundary=Boundary(ACT, 1, "001"),
        dates=(date.fromisoformat(start),),
        renumbered={},
        missing_seeds=() if source else ("act1997/539",),
        unexpected_candidates=(),
    )


def _corpus() -> FakeCorpus:
    """The synthetic corpus plus Part 16's dating provisions, so the window is grounded."""
    return build_corpus(
        {
            (ACT, "001"): [
                section(
                    ACT,
                    "001",
                    "535",
                    "When does this Part have effect?",
                    "This Part has effect and is taken always to have had effect on and after "
                    "29 March 2020.",
                ),
                section(
                    ACT,
                    "001",
                    "615",
                    "Repeal of Part",
                    "This Part is repealed on-\n(a) 28 March 2021; or",
                ),
            ]
        }
    )


def _passed(*checks: str) -> CheckSet:
    out = CheckSet()
    for check in checks:
        out.add(CheckResult(check, check, "passed"))
    return out


# ---- targets.yaml ---------------------------------------------------------------------


class TestTargets:
    def test_params_empty_marks_a_rule_parameterless(self, tmp_path: Path) -> None:
        targets = tmp_path / "targets.yaml"
        targets.write_text(
            "rules:\n"
            "  vic.rent_increase.covid_suspension:\n"
            "    seeds: [{act_id: a, section_id: '539'}]\n"
            "    params: {}\n"
            "    in_force:\n"
            "      from: 2020-03-29\n"
            "      to: 2021-03-28\n"
            "      grounding:\n"
            "        - {act_id: a, section_id: '535', version_label: '092',\n"
            "           text: 'on and after 29 March 2020'}\n"
            "      principle: p\n"
            "      reason: r\n",
            encoding="utf-8",
        )
        spec = load_targets(targets)[RULE]
        assert spec.parameterless
        assert spec.resolutions.in_force is not None
        assert spec.resolutions.in_force.start == WINDOW_START
        # The pack-only verify accepts the stated start, as it does a displaced bound.
        assert date(2020, 3, 29) in stated_dates(targets)

    def test_the_committed_covid_rule_is_parameterless_with_a_grounded_window(self) -> None:
        spec = load_targets(Path(__file__).resolve().parents[2] / "rulegen" / "targets.yaml")[RULE]
        assert spec.parameterless
        assert spec.resolutions.in_force is not None
        assert set(resolutions.grounded_dates(spec.resolutions.windows)) == {
            WINDOW_START,
            WINDOW_END,
        }

    def test_a_rule_with_params_is_not_parameterless(self, bond_spec: RuleTargetSpec) -> None:
        assert not bond_spec.parameterless

    def test_an_empty_window_is_refused(self) -> None:
        with pytest.raises(resolutions.ResolutionError):
            resolutions.parse(
                {
                    "in_force": {
                        "from": "2021-01-01",
                        "to": "2020-01-01",
                        "principle": "p",
                        "reason": "r",
                    }
                },
                "",
            )


# ---- the gate: rule-level verification ---------------------------------------------------


class TestRuleVerified:
    def test_value_checks_not_applicable_and_the_rest_passed_is_verified(self) -> None:
        checks = _passed("V8", "V12", "V14")
        for check in ("V2", "V3", "V4", "V5", "V6", "V7", "V9", "V10"):
            checks.add(CheckResult(check, check, "not_applicable"))
        assert checks.rule_verified()
        assert checks.rule_blocking() == []

    def test_a_missing_v12_or_v14_still_blocks(self) -> None:
        """Absence is not success, for a rule without values too."""
        checks = _passed("V8")
        for check in ("V2", "V3", "V4", "V5", "V6", "V7", "V9", "V10"):
            checks.add(CheckResult(check, check, "not_applicable"))
        assert not checks.rule_verified()
        assert checks.rule_blocking() == ["V12:not run", "V14:not run"]

    def test_not_applicable_v8_does_not_satisfy_the_gate(self) -> None:
        checks = CheckSet()
        for check in REQUIRED_FOR_VERIFIED:
            checks.add(CheckResult(check, check, "not_applicable"))
        assert "V8:not_applicable" in checks.rule_blocking()
        assert "V12:not_applicable" in checks.rule_blocking()

    def test_a_valued_rule_still_needs_its_value_checks(self) -> None:
        """The relaxed set is only for rules with no values: per value, V2 n/a still blocks."""
        checks = CheckSet()
        for check in REQUIRED_FOR_VERIFIED:
            outcome = "not_applicable" if check == "V2" else "passed"
            checks.add(CheckResult(check, check, outcome, param="x"))  # type: ignore[arg-type]
        assert not checks.verified("x")
        assert checks.blocking("x") == ["V2:not_applicable"]


# ---- the in-force window -----------------------------------------------------------------


class TestInForce:
    def test_the_first_version_starts_on_the_stated_day(self) -> None:
        corpus = _corpus()
        timeline = [_iv("2011-01-01", "2020-04-25", source=False), _iv("2020-04-25", None)]
        [head] = apply_in_force(timeline, _window(), corpus)
        assert (head.start, head.end) == (WINDOW_START, WINDOW_END)
        assert head.boundary is None  # nothing commenced on 29 March 2020
        assert head.interval_id == f"{RULE}@2020-04-25"  # keeps its own reading

    def test_intervals_outside_the_window_are_dropped(self) -> None:
        timeline = [
            _iv("2011-01-01", "2020-04-25", source=False),
            _iv("2020-04-25", "2020-07-01"),
            _iv("2020-07-01", "2021-03-28"),
            _iv("2021-03-28", None, source=False),
        ]
        out = apply_in_force(timeline, _window(), _corpus())
        assert [(i.start, i.end) for i in out] == [
            (WINDOW_START, date(2020, 7, 1)),
            (date(2020, 7, 1), WINDOW_END),
        ]

    def test_no_source_in_the_window_gives_no_version(self) -> None:
        assert apply_in_force([_iv("2011-01-01", None, source=False)], _window(), _corpus()) == []

    def test_v8_accepts_the_stated_start_without_a_boundary(self) -> None:
        stated = resolutions.grounded_dates([_window()])
        head = dataclasses.replace(
            _iv("2020-04-25", None), start=WINDOW_START, end=WINDOW_END, boundary=None
        )
        results = dates.check_interval(head, _corpus(), grounded=stated)
        assert [r.outcome for r in results] == ["passed", "passed", "passed"]
        typo = dataclasses.replace(head, start=date(2020, 3, 30))
        assert "failed" in [
            r.outcome for r in dates.check_interval(typo, _corpus(), grounded=stated)
        ]


# ---- compile ------------------------------------------------------------------------------


class TestCompile:
    def test_no_reading_stands_in_for_route_a_honestly(self) -> None:
        readings = no_reading(
            _spec(), [_iv("2020-04-25", None), _iv("2011-01-01", None, source=False)]
        )
        [(interval_id, route)] = readings.items()
        assert interval_id == f"{RULE}@2020-04-25"
        assert route.model == NO_READING_MODEL
        assert route.samples == []
        assert route.consensus is not None and route.consensus.params == []

    def test_build_versions_needs_no_extraction(self) -> None:
        timeline = [_iv("2011-01-01", "2020-04-25", source=False), _iv("2020-04-25", None)]
        [version] = build_versions(_spec(), timeline, {}, _corpus(), act_id=ACT)
        assert (version.effective_from, version.effective_to) == (WINDOW_START, WINDOW_END)
        assert version.parameterless
        grid = version.checks.grid()
        for check in ("V2", "V3", "V4", "V5", "V6", "V7", "V9", "V10"):
            assert grid[check] == "not_applicable", check
        assert grid["V8"] == "passed"

    def test_pass_one_keeps_it_off_and_pass_two_enables_it(self) -> None:
        timeline = [_iv("2020-04-25", None)]
        [first] = build_versions(_spec(), timeline, {}, _corpus(), act_id=ACT)
        enabled, reasons = decide_enabled(first)
        assert not enabled
        assert reasons == ["rule: V12:not run, V14:not run"]

        feedback = PackFeedback(
            v12={RULE: [CheckResult("V12", "golden", "passed")]},
            v14={(RULE, 1): [CheckResult("V14", "mutation", "passed")]},
        )
        [second] = build_versions(_spec(), timeline, {}, _corpus(), act_id=ACT, feedback=feedback)
        assert decide_enabled(second) == (True, [])
        assert rule_status(second) == "machine_verified"

    def test_a_failed_pack_level_check_keeps_it_off(self) -> None:
        feedback = PackFeedback(
            v12={RULE: [CheckResult("V12", "golden", "failed", "v1_first_day: wrong")]},
            v14={(RULE, 1): [CheckResult("V14", "mutation", "passed")]},
        )
        [version] = build_versions(
            _spec(), [_iv("2020-04-25", None)], {}, _corpus(), act_id=ACT, feedback=feedback
        )
        enabled, reasons = decide_enabled(version)
        assert not enabled
        assert any("V12" in r for r in reasons)

    def test_an_ungrounded_window_fails_the_build(self) -> None:
        forged = dataclasses.replace(
            _window(),
            start=date(2020, 3, 1),
        )
        with pytest.raises(Exception, match="not grounded"):
            build_versions(_spec(forged), [_iv("2020-04-25", None)], {}, _corpus(), act_id=ACT)

    def test_the_rendered_rule_loads_and_breaches_inside_the_window(self, tmp_path: Path) -> None:
        feedback = PackFeedback(
            v12={RULE: [CheckResult("V12", "golden", "passed")]},
            v14={(RULE, 1): [CheckResult("V14", "mutation", "passed")]},
        )
        [version] = build_versions(
            _spec(), [_iv("2020-04-25", None)], {}, _corpus(), act_id=ACT, feedback=feedback
        )
        version = dataclasses.replace(version, act_version=90)
        yaml_path, evidence, enabled, reasons = write_version(
            version,
            pack_dir=tmp_path / "pack",
            evidence_dir=tmp_path / "rulegen" / "out" / "evidence",
            env=environment(),
        )
        assert enabled, reasons
        spec = RuleSpec.model_validate(yaml.safe_load(yaml_path.read_text(encoding="utf-8")))
        assert spec.constants == {} and spec.inputs.required == []
        assert spec.citation.section_id == "539"
        assert spec.verification() == "machine_verified"
        assert '"parameterless": true' in evidence.read_text(encoding="utf-8")

        engine = Engine(load_pack(yaml_path.parent, env="prod", evidence_root=tmp_path))
        for notice, outcome in (
            (date(2020, 6, 1), Outcome.BREACH),
            (date(2021, 3, 28), Outcome.NOT_ASSESSED),
        ):
            timeline = Timeline(
                agreement_date=date(2019, 1, 1),
                assessment_date=date(2026, 9, 28),
                notice_date=notice,
            )
            [r] = engine.determine(UUID(int=1), {}, timeline, [], mode="production").results
            assert r.outcome is outcome, notice
            if outcome is Outcome.BREACH:
                assert r.params == {"notice_date": notice.isoformat()}


# ---- the pipeline never asks a model about it -------------------------------------------


class _Refuses:
    """A route A / route B client that fails the test if it is ever asked anything."""

    model = "refuses"

    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"a parameter-less rule was sent to a model ({name})")


class TestPipeline:
    def test_extraction_stages_skip_the_rule(self) -> None:
        pipeline = Pipeline(corpus=_corpus(), specs={RULE: _spec()}, regulations=(), acts={})
        pipeline.intervals[RULE] = [_iv("2020-04-25", None)]
        pipeline.extract(_Refuses(), samples=1)  # type: ignore[arg-type]
        pipeline.extract_b(_Refuses())  # type: ignore[arg-type]
        pipeline.read_secondary(_Refuses())  # type: ignore[arg-type]
        assert pipeline.extractions[RULE] == {}
        assert pipeline.route_b[RULE] == {}
        assert pipeline.route_c[RULE] == []

    def test_the_independent_key_lists_it_by_its_dates_alone(self) -> None:
        rules, missing = independent.build(
            {RULE: [_iv("2020-04-25", None)]},
            {},
            {},
            parameterless={RULE: [(WINDOW_START, WINDOW_END)]},
        )
        assert rules[RULE] == [{"version": 1, "from": "2020-03-29", "to": "2021-03-28"}]
        assert RULE not in missing
