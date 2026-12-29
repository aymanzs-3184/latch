"""V14 — mutation testing: does the check stack actually bite?

§4: "mutate each value (90→60, 900→901, a date +1 day) → at least one of V12, the evaluation
oracle or V6 must fail. Catches checks that don't actually bite. Build fails."

Every mutation is applied to a **copy** of the compiled pack, one at a time, by editing exactly
one line of one rule file (so everything else stays byte-identical). The mutated pack is then
put through the checks that can run offline against a pack:

- V1  — the loader (a date mutation can make two versions overlap);
- V8  — a mutated date that is no longer a commencement date;
- V11 — the formal properties;
- V12 — the **original** generated golden cases, run on the mutated pack.

V6 and the evaluation oracle (V15) cannot run on a mutated pack here — V6 compares route A with
guidance, not the pack, and the oracle needs the corpus — so they are listed as "not run".

Verdict per mutation: **killed** (some check failed) → `passed`; **survived** while V12 actually
ran for that rule → `failed` (a check that should bite did not); survived only because the
catching checks could not run (V12 inconclusive — e.g. the bond-lodgement cases that need
`Timeline.bond_lodged_date`, contract change I-001) → `inconclusive`. A value is only verified
when every mutation of it is killed.

Mutations:
- each constant value: +1 unit, and the **neighbouring version's** value where it differs (the
  realistic error: an old number applied to a new period, 90→60);
- each `effective_from` and closed `effective_to`: +1 day.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Final

import yaml

from rulegen.verify import CheckResult, formal, golden

NAME = "every mutation is caught by at least one check"

_CONST: Final = re.compile(r'^(\s+)([a-z_]+): \{ value: "([0-9.]+)"(.*)$')
_DATE: Final = re.compile(r"^(effective_from|effective_to): (\d{4}-\d{2}-\d{2})\s*$")


@dataclass(frozen=True, slots=True)
class Mutation:
    rule_id: str
    version: int
    filename: str
    target: str  # a constant's name, "effective_from" or "effective_to"
    original: str
    mutated: str

    @property
    def label(self) -> str:
        return f"{self.rule_id} v{self.version} {self.target} {self.original}->{self.mutated}"


def _plus_one(value: str) -> str:
    d = Decimal(value)
    step = Decimal(1) if d == d.to_integral_value() and "." not in value else Decimal("1.00")
    return str(d + step)


def mutations(pack_dir: Path) -> list[Mutation]:
    """Every mutation of every rule file, in a stable order."""
    files = sorted(pack_dir.glob("*.yaml"))
    parsed = {f.name: yaml.safe_load(f.read_text(encoding="utf-8")) for f in files}
    by_rule: dict[str, list[dict[str, object]]] = {}
    for name in sorted(parsed):
        doc = parsed[name]
        by_rule.setdefault(str(doc["id"]), []).append({**doc, "_file": name})

    out: list[Mutation] = []
    for rule_id, docs in sorted(by_rule.items()):
        docs.sort(key=lambda d: int(str(d["version"])))
        for i, doc in enumerate(docs):
            version = int(str(doc["version"]))
            fname = str(doc["_file"])
            constants = doc.get("constants") or {}
            assert isinstance(constants, dict)
            neighbours = [docs[j] for j in (i - 1, i + 1) if 0 <= j < len(docs)]
            for cname, spec in sorted(constants.items()):
                if not isinstance(spec, dict) or "value" not in spec:
                    continue
                value = str(spec["value"])
                candidates = [_plus_one(value)]
                for n in neighbours:
                    n_constants = n.get("constants") or {}
                    other = n_constants.get(cname) if isinstance(n_constants, dict) else None
                    if isinstance(other, dict) and str(other.get("value")) not in (value, "None"):
                        candidates.append(str(other["value"]))
                for mutated in dict.fromkeys(candidates):
                    out.append(Mutation(rule_id, version, fname, cname, value, mutated))
            for field in ("effective_from", "effective_to"):
                when = doc.get(field)
                if isinstance(when, date):
                    out.append(
                        Mutation(
                            rule_id,
                            version,
                            fname,
                            field,
                            when.isoformat(),
                            (when + timedelta(days=1)).isoformat(),
                        )
                    )
    return out


def apply(mutation: Mutation, pack_dir: Path) -> None:
    """Rewrite the one line of `pack_dir/<file>` that holds the mutated value."""
    path = pack_dir / mutation.filename
    lines = path.read_text(encoding="utf-8").split("\n")
    hits = 0
    for k, line in enumerate(lines):
        if mutation.target.startswith("effective_"):
            m = _DATE.match(line)
            if m and m.group(1) == mutation.target and m.group(2) == mutation.original:
                lines[k] = f"{mutation.target}: {mutation.mutated}"
                hits += 1
        else:
            m = _CONST.match(line)
            if m and m.group(2) == mutation.target and m.group(3) == mutation.original:
                lines[k] = f'{m.group(1)}{m.group(2)}: {{ value: "{mutation.mutated}"{m.group(4)}'
                hits += 1
    if hits != 1:
        raise ValueError(f"{mutation.label}: expected exactly one line to mutate, found {hits}")
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def run(
    pack_dir: Path,
    cases_by_rule: Mapping[str, Sequence[golden.Case]],
    commencements: set[date],
    *,
    evidence_root: Path,
) -> dict[tuple[str, int], list[CheckResult]]:
    """{(rule_id, version): one V14 result per mutation of that version}."""
    out: dict[tuple[str, int], list[CheckResult]] = {}
    for mutation in mutations(pack_dir):
        killed, v12 = _caught_by(mutation, pack_dir, cases_by_rule, commencements, evidence_root)
        param = None if mutation.target.startswith("effective_") else mutation.target
        if killed:
            result = CheckResult(
                "V14", NAME, "passed", f"{mutation.label} caught by {', '.join(killed)}", param
            )
        elif v12 is not None and v12.outcome == "passed":
            result = CheckResult(
                "V14", NAME, "failed", f"{mutation.label} SURVIVED V1, V8, V11 and V12", param
            )
        else:
            why = v12.detail if v12 is not None else "no V12 cases for this rule"
            result = CheckResult(
                "V14",
                NAME,
                "inconclusive",
                f"{mutation.label} not caught, and V12 could not fully run ({why}); "
                "V6 and the oracle (V15) do not run on a mutated pack",
                param,
            )
        out.setdefault((mutation.rule_id, mutation.version), []).append(result)
    return out


def _caught_by(
    mutation: Mutation,
    pack_dir: Path,
    cases_by_rule: Mapping[str, Sequence[golden.Case]],
    commencements: set[date],
    evidence_root: Path,
) -> tuple[list[str], CheckResult | None]:
    """(checks that failed on the mutant, the mutant's V12 verdict for its rule)."""
    killed: list[str] = []
    with tempfile.TemporaryDirectory(prefix="rulegen-mutant-") as tmp:
        work = Path(tmp) / "pack"
        shutil.copytree(pack_dir, work)
        apply(mutation, work)
        if mutation.target.startswith("effective_") and (
            date.fromisoformat(mutation.mutated) not in commencements
        ):
            killed.append("V8")
        v1, pack = formal.check_loads(work, evidence_root=evidence_root)
        if pack is None or any(r.outcome == "failed" for r in v1):
            return [*killed, "V1"], None
        if any(r.outcome == "failed" for r in formal.check_properties(pack)):
            killed.append("V11")
        cases = {mutation.rule_id: list(cases_by_rule.get(mutation.rule_id, []))}
        v12 = next(iter(golden.check(pack, cases)), None)
        if v12 is not None and v12.outcome == "failed":
            killed.append("V12")
    return killed, v12


__all__ = ["NAME", "Mutation", "apply", "mutations", "run"]
