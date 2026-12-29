"""RG5 — merging intervals into rule versions, assigning status, and rendering the YAML."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from uuid import UUID

import pytest
import yaml

from latch.contracts import Fact, FieldName, Outcome, Timeline, parse_fact
from latch.rules.constants import PENDING_LEGAL_REVIEW
from latch.rules.engine import Engine
from latch.rules.loader import PackError, load_pack
from latch.rules.schema import RuleSpec
from rulegen.compile import (
    BOND_TOLERANCE,
    RuleVersion,
    build_versions,
    decide_enabled,
    environment,
    evidence_json,
    merge_equal_params,
    run_value_checks,
    status_for,
    write_version,
)
from rulegen.discover import RuleTargetSpec, Target
from rulegen.intervals import Boundary, Interval
from rulegen.schema import ParamValue, Quote, RouteResult, RuleExtraction
from rulegen.tests.conftest import ACT, REG_NEW, FakeCorpus
from rulegen.verify import REQUIRED_FOR_VERIFIED, CheckResult, CheckSet

ROOT = Path(__file__).resolve().parents[2]


def _consensus(route: RouteResult) -> RuleExtraction:
    """The voted reading, asserted present — every fixture in this module builds one."""
    assert route.consensus is not None
    return route.consensus


def iv(start: str, end: str | None, *, candidates: tuple[str, ...] = ()) -> Interval:
    """An interval with a source. `targets` must be non-empty or `no_source` is True and the
    interval is dropped before it ever reaches the merge."""
    return Interval(
        rule_id="vic.bond.maximum",
        interval_id=f"vic.bond.maximum@{start}",
        start=date.fromisoformat(start),
        end=date.fromisoformat(end) if end else None,
        targets=(
            Target(
                act_id=ACT,
                section_id="31",
                version_label="002",
                text_sha="a" * 64,
                via=("seed",),
            ),
        ),
        boundary=Boundary(act_id=ACT, version_no=2, version_label="002"),
        dates=(date.fromisoformat(start),),
        renumbered={},
        missing_seeds=(),
        unexpected_candidates=candidates,
    )


def result(interval_id: str, threshold: str | None, *, structural: bool = False) -> RouteResult:
    reading = RuleExtraction(
        rule_id="vic.bond.maximum",
        interval_id=interval_id,
        params=[
            ParamValue(
                name="rent_threshold",
                value=threshold,
                unit="AUD_per_week",
                quote=Quote(
                    act_id=REG_NEW,
                    section_id="17",
                    version_label="001",
                    text="the prescribed amount is $900",
                )
                if threshold
                else None,
            ),
            ParamValue(
                name="cap_months",
                value="1",
                unit="months",
                quote=Quote(act_id=ACT, section_id="31", version_label="002", text="for one month"),
            ),
        ],
        rule_applies=True,
        structural_change=structural,
    )
    return RouteResult(
        route="a",
        rule_id="vic.bond.maximum",
        interval_id=interval_id,
        model="claude-code-session:test",
        prompt_version="route_a_v1",
        samples=[reading],
        consensus=reading,
        agreement={"rent_threshold": 1, "cap_months": 1},
    )


class TestMerge:
    def test_consecutive_intervals_with_the_same_values_become_one_version(self) -> None:
        """Discovery over-splits on purpose: any target section changing opens an interval, even
        one that holds no value. Without this the pack would carry nine versions of the
        rent-increase rule where the law has two."""
        intervals = [iv("2021-03-29", "2022-09-07"), iv("2022-09-07", None)]
        extractions = {i.interval_id: result(i.interval_id, "900.00") for i in intervals}
        merged = merge_equal_params(intervals, extractions)
        assert len(merged) == 1
        assert merged[0][0].start == date(2021, 3, 29)
        assert len(merged[0][1]) == 2

    def test_a_changed_value_starts_a_new_version(self) -> None:
        intervals = [iv("2011-01-01", "2021-03-29"), iv("2021-03-29", None)]
        extractions = {
            intervals[0].interval_id: result(intervals[0].interval_id, "350.00"),
            intervals[1].interval_id: result(intervals[1].interval_id, "900.00"),
        }
        assert len(merge_equal_params(intervals, extractions)) == 2

    def test_a_structural_change_splits_even_when_the_values_match(self) -> None:
        """Same numbers, different shape: the two periods have a different `enabled`, so they
        cannot share a rule version."""
        intervals = [iv("2011-01-01", "2021-03-29"), iv("2021-03-29", None)]
        extractions = {
            intervals[0].interval_id: result(intervals[0].interval_id, "900.00", structural=True),
            intervals[1].interval_id: result(intervals[1].interval_id, "900.00"),
        }
        assert len(merge_equal_params(intervals, extractions)) == 2

    def test_an_interval_with_no_source_produces_no_version(self) -> None:
        """A lease anchored there gets NOT_ASSESSED / no_version_in_force, which is the honest
        answer when the law for that date cannot be read."""
        empty = Interval(
            rule_id="vic.bond.maximum",
            interval_id="vic.bond.maximum@1997-07-01",
            start=date(1997, 7, 1),
            end=date(2011, 1, 1),
            targets=(),
            boundary=None,
            dates=(),
            renumbered={},
            missing_seeds=(),
            unexpected_candidates=(),
        )
        assert merge_equal_params([empty], {}) == []

    def test_an_interval_with_no_extraction_produces_no_version(self) -> None:
        assert merge_equal_params([iv("2021-03-29", None)], {}) == []

    def test_rule_applies_false_produces_no_version(self) -> None:
        interval = iv("2021-03-29", None)
        base = result(interval.interval_id, "900.00")
        assert base.consensus is not None
        inapplicable = base.model_copy(
            update={"consensus": base.consensus.model_copy(update={"rule_applies": False})}
        )
        assert merge_equal_params([interval], {interval.interval_id: inapplicable}) == []

    def test_versions_are_numbered_from_one_without_gaps(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        intervals = [iv("2011-01-01", "2021-03-29"), iv("2021-03-29", None)]
        extractions = {
            intervals[0].interval_id: result(intervals[0].interval_id, "350.00"),
            intervals[1].interval_id: result(intervals[1].interval_id, "900.00"),
        }
        versions = build_versions(bond_spec, intervals, extractions, corpus, act_id=ACT)
        assert [v.version for v in versions] == [1, 2]
        assert versions[0].effective_to == versions[1].effective_from


class TestStatus:
    def _version(
        self,
        *,
        checks: CheckSet,
        candidates: tuple[str, ...] = (),
        structural: bool = False,
    ) -> RuleVersion:
        interval = iv("2021-03-29", None, candidates=candidates)
        route = result(interval.interval_id, "900.00", structural=structural)
        return RuleVersion(
            rule_id="vic.bond.maximum",
            version=1,
            effective_from=date(2021, 3, 29),
            effective_to=None,
            act_version=98,
            boundary=interval.boundary,
            extraction=_consensus(route),
            checks=checks,
            intervals=(interval,),
            route_a=route,
        )

    def _all_passed(self) -> CheckSet:
        checks = CheckSet()
        for param in ("rent_threshold", "cap_months"):
            for name in REQUIRED_FOR_VERIFIED:
                checks.add(CheckResult(name, name, "passed", param=param))
        return checks

    def test_every_check_passing_gives_machine_verified_and_enabled(self) -> None:
        version = self._version(checks=self._all_passed())
        assert status_for(version.checks, "rent_threshold") == "machine_verified"
        enabled, reasons = decide_enabled(version)
        assert enabled and reasons == []

    def test_an_inconclusive_check_leaves_the_value_pending(self) -> None:
        checks = self._all_passed()
        checks.add(CheckResult("V4", "V4", "inconclusive", param="rent_threshold"))
        version = self._version(checks=checks)
        assert status_for(version.checks, "rent_threshold") == PENDING_LEGAL_REVIEW

    def test_unexpected_candidates_block_enabling(self) -> None:
        """An incomplete source set means the rule may be confidently wrong."""
        version = self._version(
            checks=self._all_passed(), candidates=("rta1997vic s40: Limit on rent in advance",)
        )
        enabled, reasons = decide_enabled(version)
        assert not enabled
        assert any("unexpected_candidates" in r for r in reasons)

    def test_a_structural_change_blocks_enabling(self) -> None:
        version = self._version(checks=self._all_passed(), structural=True)
        enabled, reasons = decide_enabled(version)
        assert not enabled
        assert any("structural_change" in r for r in reasons)

    def test_the_reasons_say_which_check_is_missing(self) -> None:
        version = self._version(checks=CheckSet())
        _enabled, reasons = decide_enabled(version)
        assert any("V2:not run" in r for r in reasons)

    def test_run_value_checks_covers_every_value_level_check(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """V2-V7, V8 and V10 per interval; V9 needs the neighbouring versions and V12/V14 a
        compiled pack, so they are added later (build_versions, pass 2)."""
        interval = iv("2021-03-29", None)
        checks = run_value_checks(
            bond_spec, interval, result(interval.interval_id, "900.00"), corpus
        )
        assert set(checks.grid()) == {"V2", "V3", "V4", "V5", "V6", "V7", "V8", "V10"}


class TestRender:
    def _written(
        self,
        tmp_path: Path,
        corpus: FakeCorpus,
        bond_spec: RuleTargetSpec,
        threshold: str | None = "900.00",
        structural: bool = False,
    ) -> tuple[Path, Path, bool, list[str]]:
        intervals = [iv("2021-03-29", None)]
        extractions = {
            intervals[0].interval_id: result(
                intervals[0].interval_id, threshold, structural=structural
            )
        }
        [version] = build_versions(bond_spec, intervals, extractions, corpus, act_id=ACT)
        return write_version(
            version,
            pack_dir=tmp_path / "pack",
            evidence_dir=tmp_path / "evidence",
            env=environment(),
        )

    def test_the_rendered_file_validates_as_a_rulespec(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """The contract is bundle A's, and rulegen never gets to decide what a valid rule is."""
        yaml_path, _ev, _enabled, _reasons = self._written(tmp_path, corpus, bond_spec)
        spec = RuleSpec.model_validate(yaml.safe_load(yaml_path.read_text(encoding="utf-8")))
        assert spec.id == "vic.bond.maximum"
        assert spec.effective_from == date(2021, 3, 29)
        assert spec.constants["rent_threshold"].value == "900.00"
        assert spec.tolerance == BOND_TOLERANCE

    def test_the_file_says_it_is_generated_and_names_its_generator(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        yaml_path, _ev, _enabled, _reasons = self._written(tmp_path, corpus, bond_spec)
        head = yaml_path.read_text(encoding="utf-8")
        assert "GENERATED by rulegen -- do not edit" in head
        assert "claude-code-session:test" in head

    def test_a_values_source_points_at_the_provision_it_was_read_from(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """`rent_threshold` comes from the Regulations, not from s 31 — and the file has to say
        so, or a reviewer cannot find the text."""
        yaml_path, _ev, _enabled, _reasons = self._written(tmp_path, corpus, bond_spec)
        spec = RuleSpec.model_validate(yaml.safe_load(yaml_path.read_text(encoding="utf-8")))
        source = spec.constants["rent_threshold"].source
        assert source is not None
        assert (source.act_id, source.section_id) == (REG_NEW, "17")

    def test_the_citation_is_the_rules_own_provision_not_the_values(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """A renter reading "your bond may be too high" should be shown s 31, not the regulation
        that happens to set the threshold."""
        yaml_path, _ev, _enabled, _reasons = self._written(tmp_path, corpus, bond_spec)
        spec = RuleSpec.model_validate(yaml.safe_load(yaml_path.read_text(encoding="utf-8")))
        assert (spec.citation.act_id, spec.citation.section_id) == ("rta1997vic", "31")

    def test_a_pending_value_makes_the_citation_pending_too(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """`RuleSpec.verification()` takes the weakest status; the citation must not claim more
        than the values behind it."""
        yaml_path, _ev, _enabled, _reasons = self._written(tmp_path, corpus, bond_spec)
        spec = RuleSpec.model_validate(yaml.safe_load(yaml_path.read_text(encoding="utf-8")))
        assert spec.citation.status == PENDING_LEGAL_REVIEW
        assert spec.verification() == "pending"

    def test_the_evidence_sha_in_the_yaml_matches_the_evidence_file(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """Loader check 7: an enabled rule's evidence must hash to what the file says."""
        yaml_path, evidence_path, _enabled, _reasons = self._written(tmp_path, corpus, bond_spec)
        spec = RuleSpec.model_validate(yaml.safe_load(yaml_path.read_text(encoding="utf-8")))
        actual = hashlib.sha256(evidence_path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        assert spec.evidence_sha256 == actual

    def test_rendering_twice_gives_the_same_bytes(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """V13 in miniature."""
        first = self._written(tmp_path, corpus, bond_spec)[0].read_bytes()
        second = self._written(tmp_path, corpus, bond_spec)[0].read_bytes()
        assert first == second

    def test_the_file_contains_no_natural_language_values(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """CLAUDE.md: no English in a Determination. `compute_note` is prose, but it is for a
        reviewer and never reaches the report."""
        yaml_path, _ev, _enabled, _reasons = self._written(tmp_path, corpus, bond_spec)
        spec = RuleSpec.model_validate(yaml.safe_load(yaml_path.read_text(encoding="utf-8")))
        for constant in spec.constants.values():
            assert constant.value.replace(".", "").isdigit()

    def test_a_null_value_is_not_written_as_a_constant(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """A value the Act does not state must not appear as a number in the pack."""
        yaml_path, _ev, _enabled, reasons = self._written(
            tmp_path, corpus, bond_spec, threshold=None
        )
        spec = RuleSpec.model_validate(yaml.safe_load(yaml_path.read_text(encoding="utf-8")))
        assert "rent_threshold" not in spec.constants
        assert any("no value stated" in r for r in reasons)


class TestEvidence:
    def test_the_evidence_records_every_sample_and_every_check(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        intervals = [iv("2021-03-29", None)]
        extractions = {intervals[0].interval_id: result(intervals[0].interval_id, "900.00")}
        [version] = build_versions(bond_spec, intervals, extractions, corpus, act_id=ACT)
        payload = json.loads(evidence_json(version, enabled=False, reasons=["V4:inconclusive"]))
        assert payload["route_a"]["model"] == "claude-code-session:test"
        assert payload["route_a"]["samples"]
        assert payload["values"]["rent_threshold"]["quote"]["text"]
        assert payload["enabled"] is False
        assert payload["enabled_blocked_by"] == ["V4:inconclusive"]
        assert set(payload["check_grid"]) >= {"V2", "V3", "V4", "V5"}

    def test_the_evidence_has_no_timestamp_that_moves_between_runs(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """A clock in the evidence would break V13 on every second run."""
        intervals = [iv("2021-03-29", None)]
        extractions = {intervals[0].interval_id: result(intervals[0].interval_id, "900.00")}
        [version] = build_versions(bond_spec, intervals, extractions, corpus, act_id=ACT)
        assert evidence_json(version, enabled=False, reasons=[]) == evidence_json(
            version, enabled=False, reasons=[]
        )


class TestTheEnablePathWorks:
    """The Phase-2 pack is entirely `enabled: false`, because V4 and V5 are inconclusive under
    the session route. That makes it worth proving the gate is a gate and not a wall: given a
    rule whose every check passed, the generator must render `enabled: true` and bundle A's real
    loader must accept it in prod.

    Without this test, "nothing is enabled" and "nothing can ever be enabled" look identical.
    """

    def _all_passed(self) -> CheckSet:
        checks = CheckSet()
        for param in ("rent_threshold", "cap_months"):
            for name in REQUIRED_FOR_VERIFIED:
                checks.add(CheckResult(name, name, "passed", param=param))
        return checks

    @pytest.fixture
    def enabled_pack(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> tuple[Path, Path, Path, bool, list[str]]:
        """A one-rule pack whose checks all passed, written to a temporary directory."""
        intervals = [iv("2021-03-29", None)]
        extractions = {intervals[0].interval_id: result(intervals[0].interval_id, "900.00")}
        [version] = build_versions(bond_spec, intervals, extractions, corpus, act_id=ACT)
        verified = RuleVersion(
            rule_id=version.rule_id,
            version=version.version,
            effective_from=version.effective_from,
            effective_to=version.effective_to,
            act_version=98,
            boundary=version.boundary,
            extraction=version.extraction,
            checks=self._all_passed(),
            intervals=version.intervals,
            route_a=version.route_a,
        )
        yaml_path, evidence, enabled, reasons = write_version(
            verified,
            pack_dir=tmp_path / "pack",
            evidence_dir=tmp_path / "rulegen" / "out" / "evidence",
            env=environment(),
        )
        return tmp_path, yaml_path, evidence, enabled, reasons

    def test_a_fully_checked_rule_renders_as_enabled(
        self, enabled_pack: tuple[Path, Path, Path, bool, list[str]]
    ) -> None:
        _root, yaml_path, _ev, enabled, reasons = enabled_pack
        assert enabled, reasons
        spec = RuleSpec.model_validate(yaml.safe_load(yaml_path.read_text(encoding="utf-8")))
        assert spec.enabled is True
        assert spec.verification() == "machine_verified"
        assert spec.pending_items() == []

    def test_bundle_as_real_loader_accepts_it_in_prod(
        self, enabled_pack: tuple[Path, Path, Path, bool, list[str]]
    ) -> None:
        """The whole point of loader check 7: this is the gate the pack has to pass to ship."""
        root, yaml_path, _ev, _enabled, _reasons = enabled_pack
        pack = load_pack(yaml_path.parent, env="prod", require_certified=False, evidence_root=root)
        assert set(pack.rules) == {"vic.bond.maximum"}

    def test_require_certified_still_refuses_it(
        self, enabled_pack: tuple[Path, Path, Path, bool, list[str]]
    ) -> None:
        """`machine_verified` is enough by default; with the team switch on, prod needs a lawyer.
        rulegen never sets `certified_by`, so this must refuse."""
        root, yaml_path, _ev, _enabled, _reasons = enabled_pack
        with pytest.raises(PackError, match="certified_by"):
            load_pack(yaml_path.parent, env="prod", require_certified=True, evidence_root=root)

    def test_tampering_with_the_evidence_breaks_the_load(
        self, enabled_pack: tuple[Path, Path, Path, bool, list[str]]
    ) -> None:
        """The evidence sha is what stops a rule being enabled against an edited audit trail."""
        root, yaml_path, evidence, _enabled, _reasons = enabled_pack
        evidence.write_text(
            evidence.read_text(encoding="utf-8").replace('"900.00"', '"9000.00"'),
            encoding="utf-8",
            newline="\n",
        )
        with pytest.raises(PackError, match="evidence file sha256"):
            load_pack(yaml_path.parent, env="prod", require_certified=False, evidence_root=root)

    def test_the_engine_actually_applies_the_enabled_rule_in_production_mode(
        self, enabled_pack: tuple[Path, Path, Path, bool, list[str]]
    ) -> None:
        """A disabled rule answers NOT_ASSESSED / disabled in production. An enabled one has to
        reach a verdict, or `enabled: true` means nothing."""
        root, yaml_path, _ev, _enabled, _reasons = enabled_pack
        engine = Engine(load_pack(yaml_path.parent, env="prod", evidence_root=root))
        facts: dict[str, Fact] = {
            n: parse_fact(FieldName(n), v)
            for n, v in (
                ("rent_amount", "620.00"),
                ("rent_period", "week"),
                ("bond_amount", "9999.00"),
            )
        }
        determination = engine.determine(
            UUID("00000000-0000-0000-0000-000000000001"),
            facts,
            Timeline(agreement_date=date(2024, 3, 1), assessment_date=date(2026, 9, 28)),
            [],
            mode="production",
        )
        [result] = [r for r in determination.results if r.rule_id == "vic.bond.maximum"]
        assert result.outcome is Outcome.BREACH
        assert any(f.rule_id == "vic.bond.maximum" for f in determination.flags)
