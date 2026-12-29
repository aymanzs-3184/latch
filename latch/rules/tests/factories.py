"""Shared test data for the rules package."""

import hashlib
from pathlib import Path
from typing import Any

import yaml

from latch.rules.loader import RulePack, load_pack


def bond_rule(**changes: Any) -> dict[str, Any]:
    """A valid rule as a plain dict (what yaml.safe_load gives us), with overrides."""
    rule: dict[str, Any] = {
        "id": "vic.bond.maximum",
        "version": 1,
        "effective_from": "2021-03-29",
        "effective_to": None,
        "act_version": 98,
        "temporal_anchor": "agreement_date",
        "inputs": {"required": ["bond_amount"], "derived": ["weekly_rent"]},
        "constants": {"rent_threshold": {"value": "900.00", "status": "PENDING_LEGAL_REVIEW"}},
        "not_applicable_when": "weekly_rent > rent_threshold",
        "compute": {"cap": "round(weekly_rent * 52 / 12, 2)"},
        "compute_note": "CAV method",
        "tolerance": "10.00",
        "breach_when": "bond_amount > cap + tolerance",
        "severity": "high",
        "params": ["bond_amount", "cap"],
        "citation": {"section_id": "31", "status": "PENDING_LEGAL_REVIEW"},
    }
    rule.update(changes)
    return rule


def verified_rule(evidence_root: Path, **changes: Any) -> dict[str, Any]:
    """bond_rule() as rulegen would emit it once every check passed: machine_verified,
    enabled, with an evidence file written under `evidence_root` whose sha matches."""
    evidence = evidence_root / "evidence" / "vic.bond.maximum.v1.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_bytes(b'{"checks": "all passed"}\n')
    reg17 = {"act_id": "rtr2021vic", "section_id": "17", "version_no": 1}
    rule = bond_rule(
        constants={
            "rent_threshold": {"value": "900.00", "status": "machine_verified", "source": reg17}
        },
        citation={"act_id": "rta1997vic", "section_id": "31", "status": "machine_verified"},
        evidence="evidence/vic.bond.maximum.v1.json",
        evidence_sha256=hashlib.sha256(evidence.read_bytes()).hexdigest(),
        enabled=True,
    )
    rule.update(changes)
    return rule


def write_rule(pack: Path, rule: dict[str, Any], filename: str | None = None) -> None:
    """Write one rule YAML file, named <id>.v<version>.yaml unless told otherwise."""
    name = filename or f"{rule['id']}.v{rule['version']}.yaml"
    # newline="\n" so the file is LF even on Windows (the sha test relies on it)
    (pack / name).write_text(yaml.safe_dump(rule), encoding="utf-8", newline="\n")


def make_pack(pack: Path, *rules: dict[str, Any]) -> RulePack:
    """Write the given rules into `pack` and load them."""
    for rule in rules:
        write_rule(pack, rule)
    return load_pack(pack, env="test", evidence_root=pack)
