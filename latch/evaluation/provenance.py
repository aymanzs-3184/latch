"""Offline association checks for the independent key and generated corpus inputs.

Only the pack hash is compared. No legal value or expected outcome is obtained
from the tested engine, and this module never rewrites a key or manifest.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from latch import rules
from latch.config import Settings

from .harness import HarnessError, load_manifest

logger = logging.getLogger(__name__)
INDEPENDENT_PARAMS = Path("rulegen/out/independent_params.yaml")
HEADER = "# pack_fingerprint: "


class ProvenanceError(Exception):
    """Safe code, without parameter values, document contents or exception text."""


def verify_independent_params(settings: Settings, path: Path = INDEPENDENT_PARAMS) -> str:
    """Require exactly one valid header matching the real engine's public pack SHA.

    The engine factory validates the pack and normalises YAML file line endings.
    Only its RuleEngine.rule_pack_sha metadata is used, never determine()/constants.
    A stale or absent independent key is an error, not a reason to regenerate it.
    """
    try:
        headers = [
            line[len(HEADER) :]
            for line in path.read_text("utf-8").splitlines()
            if line.startswith(HEADER)
        ]
    except (OSError, UnicodeError) as exc:
        raise ProvenanceError("independent_params_unreadable") from exc
    if len(headers) != 1 or re.fullmatch(r"[0-9a-f]{64}", headers[0]) is None:
        raise ProvenanceError("independent_fingerprint_missing_or_invalid")
    if not settings.rules.pack_dir.is_dir() or not any(settings.rules.pack_dir.glob("*.yaml")):
        raise ProvenanceError("rule_pack_missing_or_empty")
    safe = settings.model_copy(
        update={
            "rules": settings.rules.model_copy(update={"mode": "real"}),
            "core": settings.core.model_copy(update={"env": "test"}),
        }
    )
    try:
        actual = rules.build_engine(safe).rule_pack_sha
    except Exception as exc:
        raise ProvenanceError("rule_pack_invalid") from exc
    if actual != headers[0]:
        raise ProvenanceError("independent_params_stale")
    return actual


def verify_generated_manifest(expected: Path, generated: Path) -> int:
    """Check all generated records against the committed key; order/newlines may differ.

    Comparing complete validated records includes truth, expected outcomes, tiers,
    labels, CI membership and PDF hashes. It cannot silently bless a regenerated
    answer key. Returns the number of matched records, never their contents.
    """
    before, after = load_manifest(expected), load_manifest(generated)
    if {c.case_id: c for c in before.cases} != {c.case_id: c for c in after.cases}:
        raise ProvenanceError("generated_manifest_mismatch")
    return len(before.cases)


def main(argv: Sequence[str] | None = None) -> int:
    """Source integrity preflight; exit 2 on failure, with safe JSON metadata only."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    pack = commands.add_parser("check", help="independent key header versus current pack")
    pack.add_argument("--independent-params", type=Path, default=INDEPENDENT_PARAMS)
    pack.add_argument("--pack-dir", type=Path)
    manifest = commands.add_parser(
        "compare-manifests", help="generated inputs versus committed key"
    )
    manifest.add_argument("--expected", type=Path, default=Path("corpus/manifest.jsonl"))
    manifest.add_argument("--generated", type=Path, required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    try:
        if args.action == "check":
            settings = Settings()
            if args.pack_dir is not None:
                settings = settings.model_copy(
                    update={"rules": settings.rules.model_copy(update={"pack_dir": args.pack_dir})}
                )
            fingerprint = verify_independent_params(settings, args.independent_params)
            metadata: dict[str, str | int] = {"pack_fingerprint": fingerprint}
        else:
            count = verify_generated_manifest(args.expected, args.generated)
            metadata = {"matched_cases": count}
    except (ProvenanceError, HarnessError) as exc:
        logger.error(json.dumps({"event": "evaluation_provenance_failed", "error": str(exc)}))
        return 2
    except ValidationError:
        logger.error(
            json.dumps({"event": "evaluation_provenance_failed", "error": "settings_invalid"})
        )
        return 2
    sys.stdout.write(json.dumps({"event": "evaluation_provenance_verified", **metadata}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
