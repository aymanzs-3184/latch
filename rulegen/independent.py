"""`rulegen/out/independent_params.yaml` — the answer key the corpus oracle reads.

Spec: `docs/plans/rule_authoring.md` §3 stage 5 ("built from B + C only"), `docs/plans/corpus.md`
"Oracle". The evaluation compares the engine — whose pack route A filled — against an oracle
whose parameters come from here. For that to mean anything, **nothing here may come from route
A**: not the values, and not the version boundaries either. So the versions are formed by
merging consecutive discovery intervals on *route B's* values (discovery's interval dates are
commencement dates from `versions.json`, not a model's output).

A rule appears only if route B read **every** interval that has a source; a rule with gaps is
listed under `missing` in the header comment instead, because a partial answer key would make
the oracle say "no version in force" where the law plainly had one. For the current version,
route C (guidance) is recorded beside each value as `agree` / `disagree` / `unchecked`.

Shape (corpus.md):

    vic.bond.maximum:
      - { version: 1, from: 2021-03-29, to: null, rent_threshold: "900.00", ... }
"""

from __future__ import annotations

import hashlib
import itertools
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any, Final

import yaml

from rulegen.intervals import Interval
from rulegen.schema import RouteResult
from rulegen.secondary import SecondaryReading

ROOT: Final = Path(__file__).resolve().parent.parent
INDEPENDENT_PATH: Final = ROOT / "rulegen" / "out" / "independent_params.yaml"

# Interpretive choices the oracle needs that no instrument states (§4 "what the checks cannot
# prove"). They are template-pinned, identical in the pack, and labelled as such here.
PINNED: Final[Mapping[str, Mapping[str, str]]] = {
    "vic.bond.maximum": {"tolerance": "10.00", "monthly_from_weekly": "weekly * 52 / 12"},
}


def build(
    intervals_by_rule: Mapping[str, Sequence[Interval]],
    route_b: Mapping[str, Mapping[str, RouteResult | str]],
    route_c: Mapping[str, Sequence[SecondaryReading]],
    *,
    parameterless: Mapping[str, Sequence[tuple[date, date | None]]] | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, str]]:
    """({rule_id: versions}, {rule_id: why it is missing}).

    `parameterless` maps a rule with no values (targets.yaml `params: {}`) to its versions'
    [from, to) dates. No route reads such a rule, so there is nothing for route A to have
    contributed: its dates come from discovery and the grounded windows in targets.yaml.
    """
    rules: dict[str, list[dict[str, Any]]] = {}
    missing: dict[str, str] = {}
    for rule_id, spans in sorted((parameterless or {}).items()):
        rules[rule_id] = [
            {
                "version": number,
                "from": start.isoformat(),
                "to": end.isoformat() if end else None,
            }
            for number, (start, end) in enumerate(spans, start=1)
        ]
    for rule_id, intervals in sorted(intervals_by_rule.items()):
        if rule_id in rules:
            continue
        live = [i for i in intervals if not i.no_source]
        readings = route_b.get(rule_id, {})
        gaps = [
            i.interval_id for i in live if not isinstance(readings.get(i.interval_id), RouteResult)
        ]
        if not live:
            missing[rule_id] = "no interval with a source"
            continue
        if gaps:
            first = readings.get(gaps[0], "route B was not run")
            reason = first if isinstance(first, str) else "no reading"
            missing[rule_id] = (
                f"route B has no reading for {len(gaps)}/{len(live)} intervals ({reason})"
            )
            continue
        pairs: list[tuple[Interval, dict[str, str | None]]] = []
        for interval in live:
            result = readings[interval.interval_id]
            assert isinstance(result, RouteResult)
            extraction = result.consensus
            if extraction is None or not extraction.rule_applies:
                continue
            pairs.append((interval, dict(extraction.values)))
        versions: list[dict[str, Any]] = []
        for number, (_key, group) in enumerate(
            itertools.groupby(pairs, key=lambda p: tuple(sorted(p[1].items()))), start=1
        ):
            members = list(group)
            entry: dict[str, Any] = {
                "version": number,
                "from": members[0][0].start.isoformat(),
                "to": members[-1][0].end.isoformat() if members[-1][0].end else None,
            }
            entry.update(members[0][1])
            entry.update(PINNED.get(rule_id, {}))
            if members[-1][0].end is None:
                entry["guidance"] = _guidance(members[0][1], route_c.get(rule_id, ()))
            versions.append(entry)
        rules[rule_id] = versions
    return rules, missing


def _guidance(
    values: Mapping[str, str | None], readings: Sequence[SecondaryReading]
) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, value in sorted(values.items()):
        stated = [
            p.value
            for r in readings
            if r.reading is not None
            for p in [r.reading.extraction.param(name)]
            if p is not None and p.value is not None
        ]
        # No route B value (it abstained): there is nothing for the guidance to agree or
        # disagree WITH. Comparing the guidance's 900 against None used to print "disagree",
        # which read as the guidance contradicting the law (found 2026-10-05).
        out[name] = (
            "unchecked"
            if not stated or value is None
            else ("agree" if all(v == value for v in stated) else "disagree")
        )
    return out


def write(
    rules: Mapping[str, list[dict[str, Any]]],
    missing: Mapping[str, str],
    *,
    route_b_model: str,
    pack_dir: Path,
    path: Path = INDEPENDENT_PATH,
) -> Path:
    """Write the file with a header saying what it is built from and what is missing.

    The header records the fingerprint of the pack it was built alongside (metadata, not a
    value), so the oracle can refuse a stale answer key: see `pack_fingerprint`.
    """
    header = [
        "# GENERATED by rulegen (independent.py) -- do not edit.",
        "# Built from route B (" + route_b_model + ") and route C (guidance) ONLY; never route A.",
        "# Read by the corpus oracle (docs/plans/corpus.md). Spec: rule_authoring.md section 3.",
        f"# pack_fingerprint: {pack_fingerprint(pack_dir)}",
    ]
    if missing:
        header.append("# missing (no entry below, so the oracle must not assess these rules):")
        header += [f"#   {rule}: {why}" for rule, why in sorted(missing.items())]
    body = yaml.safe_dump(dict(rules), sort_keys=True, default_flow_style=None) if rules else "{}\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(header) + "\n" + body, encoding="utf-8", newline="\n")
    return path


def pack_fingerprint(pack_dir: Path) -> str:
    """sha256 over the pack's rule files (name + LF-normalised bytes), sorted by name."""
    digest = hashlib.sha256()
    for f in sorted(pack_dir.glob("*.yaml")):
        body = f.read_bytes().replace(b"\r\n", b"\n")
        digest.update(f.name.encode() + b"\x00" + body + b"\x00")
    return digest.hexdigest()


def recorded_fingerprint(path: Path = INDEPENDENT_PATH) -> str | None:
    """The pack fingerprint written into the file's header, if any."""
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# pack_fingerprint: "):
            return line.removeprefix("# pack_fingerprint: ").strip()
    return None


def read(path: Path = INDEPENDENT_PATH) -> dict[str, list[dict[str, Any]]]:
    """The answer key, or {} when the file is absent or empty."""
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return dict(data or {})


__all__ = [
    "INDEPENDENT_PATH",
    "PINNED",
    "build",
    "pack_fingerprint",
    "read",
    "recorded_fingerprint",
    "write",
]
