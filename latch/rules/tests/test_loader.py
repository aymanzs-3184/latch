from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from latch.contracts import RuleId
from latch.rules.loader import PackError, load_pack
from latch.rules.resolve import resolve
from latch.rules.tests.factories import bond_rule, verified_rule, write_rule

BOND = RuleId("vic.bond.maximum")


def two_versions(pack: Path) -> None:
    write_rule(pack, bond_rule(version=1, effective_to="2025-11-25"))
    write_rule(pack, bond_rule(version=2, effective_from="2025-11-25", act_version=111))


# --- Happy path -------------------------------------------------------------------------


def test_loads_and_compiles(tmp_path):
    two_versions(tmp_path)
    pack = load_pack(tmp_path, env="test")
    versions = pack.rules[BOND]
    assert [v.spec.version for v in versions] == [1, 2]
    assert versions[0].constants == {"rent_threshold": Decimal("900.00")}
    assert versions[0].tolerance == Decimal("10.00")
    assert [name for name, _ in versions[0].compute] == ["cap"]


def test_sha_is_stable_and_ignores_line_endings(tmp_path):
    write_rule(tmp_path, bond_rule())
    first = load_pack(tmp_path, env="test").sha
    path = tmp_path / "vic.bond.maximum.v1.yaml"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))  # Windows checkout
    assert load_pack(tmp_path, env="test").sha == first


def test_sha_changes_when_a_rule_changes(tmp_path):
    write_rule(tmp_path, bond_rule())
    before = load_pack(tmp_path, env="test").sha
    write_rule(tmp_path, bond_rule(tolerance="5.00"))
    assert load_pack(tmp_path, env="test").sha != before


# --- The 8 checks -----------------------------------------------------------------------


def test_missing_folder(tmp_path):
    with pytest.raises(PackError, match="not found"):
        load_pack(tmp_path / "nope", env="test")


@pytest.mark.parametrize(
    "filename", ["bond.yaml", "vic.bond.maximum.yaml", "vic.bond.maximum.v2.yaml"]
)
def test_check1_filename_must_match(tmp_path, filename):
    write_rule(tmp_path, bond_rule(), filename=filename)
    with pytest.raises(PackError, match="filename"):
        load_pack(tmp_path, env="test")


def test_check1_unsafe_yaml_rejected(tmp_path):
    (tmp_path / "vic.bond.maximum.v1.yaml").write_text("!!python/object/apply:os.system ['x']")
    with pytest.raises(PackError):
        load_pack(tmp_path, env="test")


def test_check2_schema_errors_name_the_file(tmp_path):
    write_rule(tmp_path, bond_rule(breech_when="x"))
    with pytest.raises(PackError, match=r"vic.bond.maximum.v1.yaml"):
        load_pack(tmp_path, env="test")


def test_check3_version_gap(tmp_path):
    write_rule(tmp_path, bond_rule(version=1, effective_to="2025-11-25"))
    write_rule(tmp_path, bond_rule(version=3, effective_from="2025-11-25"))
    with pytest.raises(PackError, match="no gaps"):
        load_pack(tmp_path, env="test")


def test_check3_versions_out_of_date_order(tmp_path):
    write_rule(tmp_path, bond_rule(version=1, effective_from="2025-11-25"))
    write_rule(
        tmp_path, bond_rule(version=2, effective_from="2021-03-29", effective_to="2025-11-25")
    )
    with pytest.raises(PackError, match="start later"):
        load_pack(tmp_path, env="test")


@pytest.mark.parametrize("v1_end", [None, "2025-11-26"])
def test_check3_overlap(tmp_path, v1_end):
    write_rule(tmp_path, bond_rule(version=1, effective_to=v1_end))
    write_rule(tmp_path, bond_rule(version=2, effective_from="2025-11-25"))
    with pytest.raises(PackError, match="overlaps"):
        load_pack(tmp_path, env="test")


def test_check3_gap_between_versions_is_allowed(tmp_path):
    write_rule(tmp_path, bond_rule(version=1, effective_to="2024-01-01"))
    write_rule(tmp_path, bond_rule(version=2, effective_from="2025-01-01"))
    assert len(load_pack(tmp_path, env="test").rules[BOND]) == 2


def test_check4_anchor_must_not_change(tmp_path):
    write_rule(tmp_path, bond_rule(version=1, effective_to="2025-11-25"))
    write_rule(
        tmp_path,
        bond_rule(version=2, effective_from="2025-11-25", temporal_anchor="bond_paid_date"),
    )
    with pytest.raises(PackError, match="temporal_anchor"):
        load_pack(tmp_path, env="test")


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"breach_when": "bond_amount > nope"}, "breach_when.*unknown name"),
        ({"compute": {"cap": "weekly_rent ** 2"}}, "compute.cap"),
        # not_applicable_when runs BEFORE compute, so it can't use computed names
        ({"not_applicable_when": "cap > 1"}, "not_applicable_when.*unknown name 'cap'"),
        # a compute line can't use a line below it
        ({"compute": {"a": "b + 1", "b": "1"}, "breach_when": "a > 1", "params": []}, "compute.a"),
        ({"params": ["bond_amount", "nope"]}, "params not defined"),
    ],
)
def test_check5_expressions(tmp_path, change, match):
    write_rule(tmp_path, bond_rule(**change))
    with pytest.raises(PackError, match=match):
        load_pack(tmp_path, env="test")


@pytest.mark.parametrize("event", ["increase_effective_date", "bond_lodged_date"])
def test_check5_timeline_dates_are_usable(tmp_path, event):
    rule = bond_rule(breach_when=f"days_between(agreement_date, {event}) < 60")
    write_rule(tmp_path, rule)
    load_pack(tmp_path, env="test")


def test_check6_dates_in_order(tmp_path):
    write_rule(tmp_path, bond_rule(effective_to="2020-01-01"))
    with pytest.raises(PackError, match="effective_to"):
        load_pack(tmp_path, env="test")


@pytest.mark.parametrize("env", ["dev", "test", "prod"])
def test_check7_enabled_with_pending_values_fails_everywhere(tmp_path, env):
    write_rule(tmp_path, bond_rule(enabled=True))
    with pytest.raises(PackError, match="pending legal review"):
        load_pack(tmp_path, env=env)


@pytest.mark.parametrize("env", ["dev", "test", "prod"])
def test_check7_machine_verified_can_be_enabled(tmp_path, env):
    write_rule(tmp_path, verified_rule(tmp_path))
    pack = load_pack(tmp_path, env=env, evidence_root=tmp_path)
    assert pack.rules[BOND][0].spec.enabled


def test_check7_require_certified_needs_certified_by_in_prod(tmp_path):
    write_rule(tmp_path, verified_rule(tmp_path))
    load_pack(tmp_path, env="dev", require_certified=True, evidence_root=tmp_path)  # not prod
    with pytest.raises(PackError, match="certified_by"):
        load_pack(tmp_path, env="prod", require_certified=True, evidence_root=tmp_path)
    write_rule(tmp_path, verified_rule(tmp_path, certified_by="A. Reviewer"))
    load_pack(tmp_path, env="prod", require_certified=True, evidence_root=tmp_path)


def test_check7_enabled_needs_evidence(tmp_path):
    write_rule(tmp_path, verified_rule(tmp_path, evidence=None, evidence_sha256=None))
    with pytest.raises(PackError, match="without evidence"):
        load_pack(tmp_path, env="test", evidence_root=tmp_path)


def test_check7_evidence_file_must_exist(tmp_path):
    write_rule(tmp_path, verified_rule(tmp_path, evidence="evidence/missing.json"))
    with pytest.raises(PackError, match="not found"):
        load_pack(tmp_path, env="test", evidence_root=tmp_path)


def test_check7_evidence_sha_must_match(tmp_path):
    write_rule(tmp_path, verified_rule(tmp_path, evidence_sha256="0" * 64))
    with pytest.raises(PackError, match="sha256"):
        load_pack(tmp_path, env="test", evidence_root=tmp_path)


def test_check7_evidence_sha_ignores_line_endings(tmp_path):
    rule = verified_rule(tmp_path)
    evidence = tmp_path / rule["evidence"]
    evidence.write_bytes(evidence.read_bytes().replace(b"\n", b"\r\n"))  # Windows checkout
    write_rule(tmp_path, rule)
    load_pack(tmp_path, env="test", evidence_root=tmp_path)


def test_check7_disabled_rules_need_no_evidence(tmp_path):
    write_rule(tmp_path, bond_rule(evidence="evidence/missing.json"))
    load_pack(tmp_path, env="prod", require_certified=True, evidence_root=tmp_path)


# --- resolve ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("on", "want"),
    [
        (date(2021, 3, 28), None),  # day before v1
        (date(2021, 3, 29), 1),  # v1's first day
        (date(2025, 11, 24), 1),  # v1's last day
        (date(2025, 11, 25), 2),  # effective_to is exclusive: v2 starts
        (date(2099, 1, 1), 2),  # open-ended
    ],
)
def test_resolve(tmp_path, on, want):
    two_versions(tmp_path)
    versions = load_pack(tmp_path, env="test").rules[BOND]
    found = resolve(versions, on)
    assert (found.spec.version if found else None) == want


def test_resolve_in_gap_between_versions(tmp_path):
    write_rule(tmp_path, bond_rule(version=1, effective_to="2024-01-01"))
    write_rule(tmp_path, bond_rule(version=2, effective_from="2025-01-01"))
    versions = load_pack(tmp_path, env="test").rules[BOND]
    assert resolve(versions, date(2024, 6, 1)) is None
    v1 = resolve(versions, date(2023, 12, 31))
    assert v1 is not None and v1.spec.version == 1
