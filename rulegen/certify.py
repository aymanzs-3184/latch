"""Human sign-off for a rule version (D19) — the second way a rule can be switched on.

The first way is `machine_verified`: every automatic check passed. The second is a person
reading the cited provision, confirming each value, and recording that here, in
`rulegen/certifications.yaml`. The pack is generated, so a sign-off cannot be typed into a
rule file; it has to be an input the generator applies, like every other input.

A sign-off is tied to the **exact values** it confirmed. If a later run reads a different
value for that version (the law changed, or the reading did), the sign-off no longer applies
and the rule goes back to pending. Nobody inherits a review of a number they never saw.

What a sign-off can and cannot waive is decided in `compile.decide_enabled`: it waives the
things a person can judge by reading (an inconclusive check, a structural-change flag, a
flagged neighbouring section), never a check that actually failed or a broken pack.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Final

import yaml

log = logging.getLogger(__name__)

ROOT: Final = Path(__file__).resolve().parent.parent
CERTIFICATIONS_PATH: Final = ROOT / "rulegen" / "certifications.yaml"


class CertificationError(Exception):
    """`certifications.yaml` is malformed: a missing field, an empty name, a duplicate."""


@dataclass(frozen=True, slots=True)
class Certification:
    """One person's sign-off on one rule version."""

    rule_id: str
    effective_from: date  # identifies the version; version numbers can shift between runs
    values: Mapping[str, str]  # exactly what was confirmed, e.g. {"min_notice_days": "90"}
    certified_by: str  # who checked, e.g. "Tom Macauley (Latch team)"
    certified_on: date
    note: str  # what was read, and any known limit of the rule

    def to_json(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "effective_from": self.effective_from.isoformat(),
            "values": dict(sorted(self.values.items())),
            "certified_by": self.certified_by,
            "certified_on": self.certified_on.isoformat(),
            "note": self.note,
        }


def load(path: Path = CERTIFICATIONS_PATH) -> tuple[Certification, ...]:
    """Every sign-off in `path`; none when the file does not exist."""
    if not path.is_file():
        return ()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = raw.get("certifications") or []
    if not isinstance(entries, list):
        raise CertificationError(f"{path.name}: `certifications` must be a list")
    certs = tuple(_parse(entry, path.name) for entry in entries)
    seen: set[tuple[str, date]] = set()
    for cert in certs:
        key = (cert.rule_id, cert.effective_from)
        if key in seen:
            raise CertificationError(f"{path.name}: two sign-offs for {key[0]} from {key[1]}")
        seen.add(key)
    return certs


def find(
    certs: Sequence[Certification],
    rule_id: str,
    effective_from: date,
    values: Mapping[str, str],
) -> Certification | None:
    """The sign-off for this version, if one exists **and** it confirmed these exact values."""
    for cert in certs:
        if cert.rule_id != rule_id or cert.effective_from != effective_from:
            continue
        if dict(cert.values) == dict(values):
            return cert
        log.warning(
            "%s from %s: sign-off by %s confirmed %s but the pack now reads %s; not applied",
            rule_id,
            effective_from,
            cert.certified_by,
            dict(cert.values),
            dict(values),
        )
    return None


def _parse(entry: object, filename: str) -> Certification:
    if not isinstance(entry, dict):
        raise CertificationError(f"{filename}: each sign-off must be a mapping")
    required = ("rule_id", "effective_from", "values", "certified_by", "certified_on", "note")
    missing = [k for k in required if not entry.get(k)]
    if missing:
        raise CertificationError(f"{filename}: sign-off {entry.get('rule_id')} lacks {missing}")
    values = entry["values"]
    if not isinstance(values, dict):
        raise CertificationError(f"{filename}: {entry['rule_id']} values must be a mapping")
    return Certification(
        rule_id=str(entry["rule_id"]),
        effective_from=_as_date(entry["effective_from"]),
        # Values are compared as strings, exactly as the pack writes them ("90", "900.00").
        values={str(k): str(v) for k, v in values.items()},
        certified_by=str(entry["certified_by"]).strip(),
        certified_on=_as_date(entry["certified_on"]),
        note=str(entry["note"]).strip(),
    )


def _as_date(value: object) -> date:
    # YAML reads an unquoted 2025-11-25 as a date already; a quoted one as a string.
    return value if isinstance(value, date) else date.fromisoformat(str(value))


__all__ = ["CERTIFICATIONS_PATH", "Certification", "CertificationError", "find", "load"]
