"""PROPOSED corpus/oracle_params.py (owner D) — I-007. Bundle B wrote it; D owns and edits it.

How the corpus oracle gets its parameters (docs/plans/corpus.md "Oracle"):

1. `rulegen/out/independent_params.yaml` — routes B + C only, never route A, so the evaluation
   measures the engine against an answer key that never saw the pack's extraction (V15).
2. `corpus/oracle_params.yaml` — D's hand-written fallback, used **only** for a rule the
   independent file does not cover, and reported as such so a fallback number is never mistaken
   for independent evidence.

The independent file's header records the fingerprint of the pack it was built alongside. If the
pack has since changed, the answer key is stale: this loader raises rather than silently
comparing a new pack against old parameters. (Mirrors `rulegen.independent.pack_fingerprint`;
re-implemented here because corpus must not import rulegen or latch.rules.)

**A value can be `null`.** That is route B abstaining: it found no value it could ground
exactly in the text (e.g. `rent_threshold` for 2011-2021, where the 2019 Regulations add a
$760 long-lease figure beside the $350 one). The oracle must treat that version as NOT COVERED
for that value — report it, never compare it, never count it as agreement — and must not fill
it from the fallback file, which would pass off a hand-written number as independent evidence.

Read as data. Never imports `latch.rules`.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

import yaml

log = logging.getLogger(__name__)

ROOT: Final = Path(__file__).resolve().parent.parent
INDEPENDENT: Final = ROOT / "rulegen" / "out" / "independent_params.yaml"
FALLBACK: Final = ROOT / "corpus" / "oracle_params.yaml"
PACK: Final = ROOT / "latch" / "rules" / "pack"


class StaleAnswerKey(Exception):
    """independent_params.yaml was built for a different pack."""


@dataclass(frozen=True)
class OracleParams:
    versions: dict[str, list[dict[str, Any]]]
    origin: dict[str, Literal["independent", "fallback"]]


def _fingerprint(pack_dir: Path) -> str:
    digest = hashlib.sha256()
    for f in sorted(pack_dir.glob("*.yaml")):
        body = f.read_bytes().replace(b"\r\n", b"\n")
        digest.update(f.name.encode() + b"\x00" + body + b"\x00")
    return digest.hexdigest()


def _recorded(path: Path) -> str | None:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# pack_fingerprint: "):
            return line.removeprefix("# pack_fingerprint: ").strip()
    return None


def load(
    rule_ids: list[str],
    *,
    independent: Path = INDEPENDENT,
    fallback: Path = FALLBACK,
    pack_dir: Path = PACK,
) -> OracleParams:
    """Parameters for each rule, preferring the independent key; raises on a stale key."""
    indep: dict[str, list[dict[str, Any]]] = {}
    if independent.is_file():
        if _recorded(independent) != _fingerprint(pack_dir):
            raise StaleAnswerKey(f"{independent} was built for a different pack; re-run rulegen")
        indep = dict(yaml.safe_load(independent.read_text(encoding="utf-8")) or {})
    fb: dict[str, list[dict[str, Any]]] = {}
    if fallback.is_file():
        fb = dict(yaml.safe_load(fallback.read_text(encoding="utf-8")) or {})
    versions: dict[str, list[dict[str, Any]]] = {}
    origin: dict[str, Literal["independent", "fallback"]] = {}
    for rule_id in rule_ids:
        if rule_id in indep:
            versions[rule_id], origin[rule_id] = indep[rule_id], "independent"
        elif rule_id in fb:
            log.warning("%s: no independent parameters; using the FALLBACK constants", rule_id)
            versions[rule_id], origin[rule_id] = fb[rule_id], "fallback"
    return OracleParams(versions=versions, origin=origin)
