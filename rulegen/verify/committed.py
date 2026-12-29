"""`python -m rulegen verify --pack-only` — check the **committed** pack with committed inputs.

The full `verify` re-parses the legislation, which lives in `data/legal/raw/` — a gitignored
download a CI runner does not have. This variant needs only what is in the repository:

- the pack (`latch/rules/pack/`) and the evidence files it names;
- `latch/legal/data/versions.json` (commencement dates);
- the committed golden cases (`latch/rules/tests/golden/generated/`).

and runs every pack-level check that can run on those: **V1** (loads in prod, evidence shas
match), **V8** (every date in the pack is a commencement date), **V11** (formal properties),
**V12** (the committed golden cases agree with the engine, and regenerating them from the pack
gives the committed files — so a hand-edited pack is caught twice), and **V14** (mutation).
V13 (byte-identical re-render) needs the corpus and runs in the full `verify`.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import yaml

from latch.legal.versions import read_index
from rulegen.discover import load_targets
from rulegen.resolutions import grounded_dates
from rulegen.verify import CheckResult, CheckSet, formal, golden, mutate

V8_NAME = "every pack date is a commencement date"


def commencements(versions_json: Path) -> set[date]:
    """Every commencement date in the committed version index."""
    return {v.effective_from for v in read_index(versions_json)}


def stated_dates(targets_yaml: Path) -> set[date]:
    """Displaced-period bounds the law states in words (rulegen/resolutions.py). The full
    `verify` checks each grounding passage is verbatim in the statute; this pack-only variant
    has no statute text, so it accepts only a bound whose own passage spells it out."""
    if not targets_yaml.is_file():
        return set()
    specs = load_targets(targets_yaml)
    return {d for s in specs.values() for d in grounded_dates(s.resolutions.windows)}


def check_pack_dates(pack_dir: Path, known: set[date]) -> list[CheckResult]:
    out: list[CheckResult] = []
    for path in sorted(pack_dir.glob("*.yaml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        for field in ("effective_from", "effective_to"):
            when = doc.get(field)
            if isinstance(when, date) and when not in known:
                out.append(CheckResult("V8", V8_NAME, "failed", f"{path.name}: {field} {when}"))
    return out or [CheckResult("V8", V8_NAME, "passed", "all pack dates are commencement dates")]


def verify_committed(
    pack_dir: Path, golden_dir: Path, versions_json: Path, *, evidence_root: Path
) -> CheckSet:
    checks = CheckSet()
    v1, pack = formal.check_loads(pack_dir, evidence_root=evidence_root)
    checks.extend(v1)
    if pack is None:
        return checks
    known = commencements(versions_json) | stated_dates(evidence_root / "rulegen" / "targets.yaml")
    checks.extend(check_pack_dates(pack_dir, known))
    checks.extend(formal.check_properties(pack))

    committed = {p.stem: golden.read_cases(p) for p in sorted(golden_dir.glob("*.yaml"))}
    regenerated = {str(r): golden.generate(pack, r) for r in sorted(pack.rules)}
    stale = sorted(
        r
        for r in set(committed) | set(regenerated)
        if [c.to_yaml_obj() for c in committed.get(r, [])]
        != [c.to_yaml_obj() for c in regenerated.get(r, [])]
    )
    if stale:
        checks.add(
            CheckResult(
                "V12",
                golden.NAME,
                "failed",
                f"committed golden cases are stale for {', '.join(stale)}",
            )
        )
    checks.extend(golden.check(pack, committed))
    for results in mutate.run(pack_dir, committed, known, evidence_root=evidence_root).values():
        checks.extend(results)
    return checks


__all__ = ["check_pack_dates", "commencements", "verify_committed"]
