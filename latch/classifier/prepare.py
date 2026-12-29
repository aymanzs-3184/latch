"""Offline preparation CLI. Writes an audit, never invents completed annotations."""

import argparse
import json
import logging
from pathlib import Path

from .dataset import audit, data_sha, load_records, prepare, write_records

log = logging.getLogger(__name__)


def main() -> int:
    """Prepare explicitly supplied local JSONL; refuse to overwrite an existing run."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    output: Path = args.out
    if output.exists():
        parser.error("output already exists; use a new run directory")
    try:
        records = load_records(args.input)
        data = prepare(records)
    except ValueError as error:
        log.error("annotation preparation failed: %s", error)
        return 2
    output.mkdir(parents=True)
    report = audit(data)
    report["data_sha256"] = data_sha(records)
    (output / "audit.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    for name in ("train", "val", "test"):
        write_records(output / f"{name}.jsonl", getattr(data, name))
    log.info("annotation audit status=%s", report["status"])
    return 0 if report["status"] == "ready" else 2


if __name__ == "__main__":
    raise SystemExit(main())
