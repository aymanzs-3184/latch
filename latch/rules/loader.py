"""Load the rule pack: a folder of YAML files -> validated, compiled, hashed RulePack.

This is the only place in the rule engine that reads files, and it runs once at startup.
Each numbered check below has its own test in tests/test_loader.py.
"""

import hashlib
import itertools
import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Literal

import yaml
from pydantic import ValidationError

from latch.contracts import RuleId, TemporalAnchor

from .expr import Compiled, ExprError, compile_expr
from .schema import RuleSpec

# Event dates: on the timeline, but never used to pick a rule version.
EVENT_DATES = ("increase_effective_date", "bond_lodged_date")

# Timeline dates any rule may use (the anchors plus the event dates).
TIMELINE_NAMES = frozenset({a.value for a in TemporalAnchor} | set(EVENT_DATES))

_FILENAME = re.compile(r"^(?P<id>vic(?:\.[a-z_]+)+)\.v(?P<version>\d+)\.yaml$")


class PackError(Exception):
    """The rule pack is invalid. Startup must fail."""


@dataclass(frozen=True, slots=True)
class CompiledRule:
    """One rule version, ready to evaluate."""

    spec: RuleSpec
    not_applicable: Compiled | None
    compute: tuple[tuple[str, Compiled], ...]  # (name, expression), in file order
    breach: Compiled
    constants: dict[str, Decimal]
    tolerance: Decimal
    undetermined: Compiled | None = None


@dataclass(frozen=True, slots=True)
class RulePack:
    rules: dict[RuleId, tuple[CompiledRule, ...]]  # versions sorted by effective_from
    sha: str  # hash of every file; recorded on each Determination


def load_pack(
    pack_dir: Path,
    *,
    env: Literal["dev", "test", "prod"],
    require_certified: bool = False,
    evidence_root: Path = Path("."),
) -> RulePack:
    """Read, validate and compile every `<id>.v<version>.yaml` in `pack_dir`.

    `require_certified` is settings.rules.require_certified. A rule's `evidence` path is
    relative to `evidence_root` (the repo root in normal runs).
    """
    if not pack_dir.is_dir():
        raise PackError(f"rule pack folder not found: {pack_dir}")
    files = sorted(pack_dir.glob("*.yaml"))

    # Checks 1-2: parse each file, validate it, compile its expressions.
    by_id: dict[RuleId, list[CompiledRule]] = defaultdict(list)
    for path in files:
        spec = _read_spec(path)
        _check_enable_gate(path.name, spec, env, require_certified=require_certified)
        _check_evidence(path.name, spec, evidence_root)
        by_id[spec.id].append(_compile(path.name, spec))

    # Checks 3-4: the versions of each rule fit together.
    rules: dict[RuleId, tuple[CompiledRule, ...]] = {}
    for rule_id, versions in sorted(by_id.items()):
        versions.sort(key=lambda r: r.spec.effective_from)
        _check_versions(rule_id, [v.spec for v in versions])
        rules[rule_id] = tuple(versions)

    return RulePack(rules=rules, sha=_pack_sha(files))


def _read_spec(path: Path) -> RuleSpec:
    """Check 1: safe YAML + filename matches content. Check 2: RuleSpec validates."""
    match = _FILENAME.match(path.name)
    if match is None:
        raise PackError(f"{path.name}: filename must be <rule id>.v<version>.yaml")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        spec = RuleSpec.model_validate(raw)
    except (yaml.YAMLError, ValidationError) as e:
        raise PackError(f"{path.name}: {e}") from e
    if spec.id != match["id"] or spec.version != int(match["version"]):
        raise PackError(f"{path.name}: id/version inside the file don't match the filename")
    return spec


def _check_enable_gate(filename: str, spec: RuleSpec, env: str, *, require_certified: bool) -> None:
    """Check 7: a rule can't be switched on with unchecked legal values.

    machine_verified is enough to enable a rule, unless require_certified is on; then
    prod also needs a named person who certified it.
    """
    if not spec.enabled:
        return
    pending = spec.pending_items()
    if pending:
        raise PackError(f"{filename}: enabled but still pending legal review: {pending}")
    if require_certified and env == "prod" and spec.certified_by is None:
        raise PackError(f"{filename}: enabled in prod without certified_by (require_certified)")


def _check_evidence(filename: str, spec: RuleSpec, evidence_root: Path) -> None:
    """Check 7 (cont.): an enabled rule points at its evidence file, and the file is the one
    it was generated with (sha256 matches). This is the only other file the loader reads."""
    if not spec.enabled:
        return
    if spec.evidence is None or spec.evidence_sha256 is None:
        raise PackError(f"{filename}: enabled without evidence and evidence_sha256")
    path = evidence_root / spec.evidence
    if not path.is_file():
        raise PackError(f"{filename}: evidence file not found: {spec.evidence}")
    # LF line endings, like the pack sha, so a Windows checkout still matches.
    actual = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    if actual != spec.evidence_sha256:
        raise PackError(f"{filename}: evidence file sha256 doesn't match evidence_sha256")


def _compile(filename: str, spec: RuleSpec) -> CompiledRule:
    """Check 5: every expression compiles and only uses names the rule has."""
    # Names available before compute runs (not_applicable_when is checked first).
    base_names = (
        set(spec.inputs.required)
        | set(spec.inputs.derived)
        | set(spec.inputs.stated)
        | set(spec.constants)
        | {"tolerance"}
        | TIMELINE_NAMES
    )

    def compile_one(label: str, src: str, names: set[str]) -> Compiled:
        try:
            return compile_expr(src, names=frozenset(names), rounding=spec.rounding)
        except ExprError as e:
            raise PackError(f"{filename}: {label}: {e}") from e

    not_applicable = None
    if spec.not_applicable_when is not None:
        not_applicable = compile_one("not_applicable_when", spec.not_applicable_when, base_names)
    undetermined = None
    if spec.undetermined_when is not None:
        undetermined = compile_one("undetermined_when", spec.undetermined_when, base_names)

    # Each compute line may use the ones above it.
    names = set(base_names)
    compute = []
    for name, src in spec.compute.items():
        compute.append((name, compile_one(f"compute.{name}", src, names)))
        names.add(name)

    breach = compile_one("breach_when", spec.breach_when, names)

    unknown_params = set(spec.params) - names - set(spec.inputs.optional)
    if unknown_params:
        raise PackError(f"{filename}: params not defined anywhere: {sorted(unknown_params)}")

    return CompiledRule(
        spec=spec,
        not_applicable=not_applicable,
        compute=tuple(compute),
        breach=breach,
        constants={k: Decimal(v.value) for k, v in spec.constants.items()},
        tolerance=Decimal(spec.tolerance),
        undetermined=undetermined,
    )


def _check_versions(rule_id: str, specs: list[RuleSpec]) -> None:
    """Check 3: versions 1..n, in date order, not overlapping.
    Check 4: every version uses the same anchor date. (Check 6 is in RuleSpec.)"""
    numbers = [s.version for s in specs]  # already sorted by effective_from
    if sorted(numbers) != list(range(1, len(specs) + 1)):
        raise PackError(f"{rule_id}: versions must be 1..{len(specs)} with no gaps: {numbers}")
    if numbers != sorted(numbers):
        raise PackError(f"{rule_id}: later versions must start later: {numbers}")

    for prev, nxt in itertools.pairwise(specs):
        if prev.effective_to is None or prev.effective_to > nxt.effective_from:
            raise PackError(f"{rule_id}: v{prev.version} overlaps v{nxt.version}")

    anchors = {s.temporal_anchor for s in specs}
    if len(anchors) > 1:
        raise PackError(f"{rule_id}: all versions must use one temporal_anchor (make a new id)")


def _pack_sha(files: list[Path]) -> str:
    """Check 8: one hash over every file (line endings normalised, so Windows matches CI)."""
    h = hashlib.sha256()
    for path in files:  # already sorted by name
        h.update(path.name.encode())
        h.update(b"\0")
        h.update(path.read_bytes().replace(b"\r\n", b"\n"))
        h.update(b"\0")
    return h.hexdigest()
