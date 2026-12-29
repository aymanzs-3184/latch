"""D19 — a person's sign-off switches a rule on, but only for the values they confirmed."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
import yaml

from latch.rules.loader import load_pack
from latch.rules.schema import RuleSpec
from rulegen.certify import Certification, CertificationError, find, load
from rulegen.compile import (
    RuleVersion,
    build_versions,
    decide_enabled,
    environment,
    value_status,
    waived,
    write_version,
)
from rulegen.discover import RuleTargetSpec
from rulegen.tests.conftest import ACT, FakeCorpus
from rulegen.tests.test_compile import _consensus, iv, result
from rulegen.verify import REQUIRED_FOR_VERIFIED, CheckResult, CheckSet, Outcome

SIGNOFF = Certification(
    rule_id="vic.bond.maximum",
    effective_from=date(2021, 3, 29),
    values={"rent_threshold": "900.00", "cap_months": "1"},
    certified_by="Test Reviewer (Latch team)",
    certified_on=date(2026, 10, 7),
    note="Read s 31 and reg 17 as in force on 2021-03-29.",
)


def _checks(*, rent_threshold: Outcome = "passed") -> CheckSet:
    """Every required check passed, except V7 on rent_threshold, which gets `rent_threshold`."""
    checks = CheckSet()
    for param in ("rent_threshold", "cap_months"):
        for name in REQUIRED_FOR_VERIFIED:
            outcome: Outcome = (
                rent_threshold if (param, name) == ("rent_threshold", "V7") else "passed"
            )
            checks.add(CheckResult(name, name, outcome, param=param))
    return checks


def _version(
    *,
    checks: CheckSet,
    structural: bool = False,
    candidates: tuple[str, ...] = (),
    certification: Certification | None = None,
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
        certification=certification,
    )


# ---- the file ---------------------------------------------------------------------------


class TestLoad:
    def test_no_file_means_no_signoffs(self, tmp_path: Path) -> None:
        assert load(tmp_path / "certifications.yaml") == ()

    def test_a_signoff_is_read_with_its_values_as_strings(self, tmp_path: Path) -> None:
        path = tmp_path / "certifications.yaml"
        path.write_text(
            "certifications:\n"
            "  - rule_id: vic.rent_increase.notice_period\n"
            "    effective_from: 2025-11-25\n"
            "    values: { min_notice_days: 90 }\n"
            "    certified_by: A Reviewer\n"
            "    certified_on: 2026-10-07\n"
            "    note: Read s 44(1).\n",
            encoding="utf-8",
        )
        [cert] = load(path)
        assert cert.effective_from == date(2025, 11, 25)
        assert cert.values == {"min_notice_days": "90"}

    @pytest.mark.parametrize("field", ["certified_by", "note", "values"])
    def test_a_signoff_missing_a_field_is_refused(self, tmp_path: Path, field: str) -> None:
        entry = {
            "rule_id": "vic.rent_increase.notice_period",
            "effective_from": "2025-11-25",
            "values": {"min_notice_days": "90"},
            "certified_by": "A Reviewer",
            "certified_on": "2026-10-07",
            "note": "Read s 44(1).",
        }
        entry[field] = ""
        path = tmp_path / "certifications.yaml"
        path.write_text(yaml.safe_dump({"certifications": [entry]}), encoding="utf-8")
        with pytest.raises(CertificationError, match=field):
            load(path)

    def test_two_signoffs_for_one_version_are_refused(self, tmp_path: Path) -> None:
        entry = {
            "rule_id": "vic.rent_increase.notice_period",
            "effective_from": "2025-11-25",
            "values": {"min_notice_days": "90"},
            "certified_by": "A Reviewer",
            "certified_on": "2026-10-07",
            "note": "Read s 44(1).",
        }
        path = tmp_path / "certifications.yaml"
        path.write_text(yaml.safe_dump({"certifications": [entry, entry]}), encoding="utf-8")
        with pytest.raises(CertificationError, match="two sign-offs"):
            load(path)


class TestFind:
    def test_the_signoff_applies_to_the_values_it_confirmed(self) -> None:
        values = {"rent_threshold": "900.00", "cap_months": "1"}
        assert find([SIGNOFF], "vic.bond.maximum", date(2021, 3, 29), values) == SIGNOFF

    def test_a_changed_value_drops_the_signoff(self) -> None:
        """Nobody inherits a review of a number they never saw."""
        values = {"rent_threshold": "950.00", "cap_months": "1"}
        assert find([SIGNOFF], "vic.bond.maximum", date(2021, 3, 29), values) is None

    def test_another_version_is_not_signed_off(self) -> None:
        values = {"rent_threshold": "900.00", "cap_months": "1"}
        assert find([SIGNOFF], "vic.bond.maximum", date(2011, 1, 1), values) is None


# ---- what a sign-off waives -------------------------------------------------------------


class TestWaiver:
    def test_without_a_signoff_an_inconclusive_check_blocks(self) -> None:
        enabled, reasons = decide_enabled(_version(checks=_checks(rent_threshold="inconclusive")))
        assert not enabled
        assert any("V7:inconclusive" in r for r in reasons)

    def test_a_signoff_waives_what_reading_can_settle(self) -> None:
        version = _version(
            checks=_checks(rent_threshold="inconclusive"),
            structural=True,
            candidates=("rta1997vic s428: Renter must not use bond as rent",),
            certification=SIGNOFF,
        )
        enabled, reasons = decide_enabled(version)
        assert enabled, reasons
        set_aside = waived(version)
        assert any("V7:inconclusive" in r for r in set_aside)
        assert any("structural_change" in r for r in set_aside)
        assert any("unexpected_candidates" in r for r in set_aside)

    def test_a_signoff_never_waives_a_failed_check(self) -> None:
        """Failed means a check found a problem; the generator has to be fixed, not overruled."""
        version = _version(checks=_checks(rent_threshold="failed"), certification=SIGNOFF)
        enabled, reasons = decide_enabled(version)
        assert not enabled
        assert any("V7:failed" in r for r in reasons)

    def test_signed_off_values_are_certified(self) -> None:
        version = _version(checks=_checks(rent_threshold="inconclusive"), certification=SIGNOFF)
        assert value_status(version, "rent_threshold") == "certified"
        assert value_status(replace(version, certification=None), "rent_threshold") != "certified"


# ---- end to end: the file the loader reads ----------------------------------------------


class TestCertifiedRuleShips:
    @pytest.fixture
    def written(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> tuple[Path, Path, Path]:
        intervals = [iv("2021-03-29", None)]
        extractions = {intervals[0].interval_id: result(intervals[0].interval_id, "900.00")}
        [version] = build_versions(bond_spec, intervals, extractions, corpus, act_id=ACT)
        signed = replace(
            version, checks=_checks(rent_threshold="inconclusive"), certification=SIGNOFF
        )
        yaml_path, evidence, enabled, reasons = write_version(
            signed,
            pack_dir=tmp_path / "pack",
            evidence_dir=tmp_path / "rulegen" / "out" / "evidence",
            env=environment(),
        )
        assert enabled, reasons
        return tmp_path, yaml_path, evidence

    def test_the_rule_file_names_who_signed_it_off(self, written: tuple[Path, Path, Path]) -> None:
        _root, yaml_path, _evidence = written
        spec = RuleSpec.model_validate(yaml.safe_load(yaml_path.read_text(encoding="utf-8")))
        assert spec.enabled
        assert spec.certified_by == "Test Reviewer (Latch team)"
        assert spec.certified_on == date(2026, 10, 7)
        assert spec.verification() == "certified"
        assert spec.pending_items() == []

    def test_the_evidence_records_the_signoff_and_what_it_waived(
        self, written: tuple[Path, Path, Path]
    ) -> None:
        _root, _yaml, evidence = written
        payload = json.loads(evidence.read_text(encoding="utf-8"))
        assert payload["certification"]["certified_by"] == "Test Reviewer (Latch team)"
        assert any("V7:inconclusive" in w for w in payload["certification"]["waived"])

    def test_the_loader_accepts_it_even_with_require_certified(
        self, written: tuple[Path, Path, Path]
    ) -> None:
        root, yaml_path, _evidence = written
        pack = load_pack(yaml_path.parent, env="prod", require_certified=True, evidence_root=root)
        assert set(pack.rules) == {"vic.bond.maximum"}
