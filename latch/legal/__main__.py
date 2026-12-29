"""L5 — the legal corpus CLI. See docs/plans/legal.md "Store + CLI".

    python -m latch.legal ingest  [--offline] [--from 55] [--only rta1997vic]
    python -m latch.legal derive
    python -m latch.legal changed --version 111 [--act rta1997vic]
    python -m latch.legal verify
    python -m latch.legal export  [--out rulegen/out/sections]
    python -m latch.legal snapshot --sections 31,44,405 [--offline]
    python -m latch.legal worklist

`ingest` reads `latch/legal/data/sources.csv` + the files in `data/legal/raw`, extracts
every section, and loads `act_versions` + `act_sections`. `derive` recomputes
`section_intervals` from what was loaded. Both are safe to re-run.

Downloading lives in `rulegen/acquire.py`, not here: this CLI is offline by default and
`--offline` is accepted only so the documented invocation keeps working.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import logging
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path

from latch.config import Settings, get_settings
from latch.db.session import dispose_engines, make_sessionmaker
from latch.legal import worklist as worklist_mod
from latch.legal.diff import build_intervals, coverage_problems
from latch.legal.extract_pdf import records_for
from latch.legal.snapshot import RawRecords, SnapshotRow, snapshot_rows, write_snapshot
from latch.legal.store import LegalStore
from latch.legal.versions import (
    VersionMeta,
    by_instrument,
    close_intervals,
    missing_numbers,
    read_index,
    verify,
    write_index,
)

ROOT = Path(__file__).resolve().parents[2]
log = logging.getLogger("latch.legal")


def _store(settings: Settings) -> LegalStore:
    return LegalStore(make_sessionmaker(settings))


def read_sources_csv(path: Path) -> list[dict[str, str]]:
    """`sources.csv` as a list of rows, in file order."""
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def versions_from_sources(
    rows: Sequence[dict[str, str]], raw_dir: Path, *, from_version: int | None = None
) -> tuple[list[VersionMeta], list[str], list[str]]:
    """Build the version index from sources.csv + the files on disk.

    Returns (versions, problems, skipped). A missing file or a sha that disagrees with the
    recorded one is a **problem** and stops the ingest: `legal.md` says fail loudly on
    both, because either means the corpus does not match what was indexed.

    A version with no commencement date is **skipped**, not a problem. That is a real
    property of an as-made instrument (`rttr2021vic` is published as made, with no version
    history), not corrupt data — it simply cannot be placed on a timeline, so it cannot
    take part in intervals.
    """
    versions: list[VersionMeta] = []
    problems: list[str] = []
    skipped: list[str] = []
    for row in rows:
        label = row["version_no"]
        numeric = int("".join(c for c in label if c.isdigit()) or 0)
        if from_version is not None and numeric < from_version:
            continue
        path = raw_dir / row["filename"]
        if not path.is_file():
            problems.append(f"{row['instrument_id']} v{label}: missing file {row['filename']}")
            continue
        body = path.read_bytes()
        actual = hashlib.sha256(body).hexdigest()
        recorded = row.get("notes", "").removeprefix("sha256=")
        if recorded and recorded != actual:
            problems.append(
                f"{row['instrument_id']} v{label}: sha256 mismatch for {row['filename']}"
            )
            continue
        effective = row.get("effective_from") or ""
        if not effective:
            skipped.append(f"{row['instrument_id']} v{label}: no commencement date (as-made)")
            continue
        versions.append(
            VersionMeta(
                act_id=row["instrument_id"],
                version_label=label,
                effective_from=date.fromisoformat(effective),
                effective_to=None,
                source_url=row["source_url"],
                document_url=row["source_url"],
                sha256=actual,
                retrieved_at=datetime.fromtimestamp(path.stat().st_mtime, tz=UTC),
                filename=row["filename"],
            )
        )
    return close_intervals(versions), problems, skipped


async def cmd_ingest(args: argparse.Namespace) -> int:
    settings = get_settings()
    raw_dir = ROOT / settings.legal.raw_dir
    rows = read_sources_csv(ROOT / settings.legal.sources_csv)
    if args.only:
        rows = [r for r in rows if r["instrument_id"] in args.only]
    versions, problems, skipped = versions_from_sources(
        rows, raw_dir, from_version=args.from_version
    )
    for note in skipped:
        log.warning("skipping %s", note)
    for problem in problems:
        log.error("%s", problem)
    if problems:
        log.error("%d problem(s); nothing was loaded", len(problems))
        return 2

    write_index(versions, ROOT / settings.legal.versions_index)
    log.info("wrote %s (%d versions)", settings.legal.versions_index, len(versions))

    store = _store(settings)
    await store.upsert_versions(versions)
    # DOCX, or the PDF fallback (P9.1) with unchanged sections bridged to the next version.
    records = records_for(versions, RawRecords(raw_dir))
    total = 0
    for version in versions:
        sections = records[(version.act_id, version.version_label)]
        count = await store.replace_sections(version.act_id, version.version_label, sections)
        total += count
        log.info("%s v%s: %d sections", version.act_id, version.version_label, count)
    log.info("ingested %d versions, %d section rows", len(versions), total)
    return 0


async def cmd_derive(args: argparse.Namespace) -> int:
    settings = get_settings()
    store = _store(settings)
    index = read_index(ROOT / settings.legal.versions_index)
    all_intervals = []
    for act_id, group in by_instrument(index).items():
        shas = await store.section_shas(act_id)
        if not shas:
            log.info("%s: no section text loaded, skipping", act_id)
            continue
        intervals = build_intervals(group, shas)
        all_intervals.extend(intervals)
        log.info("%s: %d intervals from %d versions", act_id, len(intervals), len(group))
    problems = coverage_problems(all_intervals)
    for problem in problems:
        log.error("%s", problem)
    if problems:
        log.error("%d interval problem(s); nothing was written", len(problems))
        return 2
    written = await store.replace_intervals(all_intervals)
    log.info("wrote %d section_intervals", written)
    return 0


async def cmd_changed(args: argparse.Namespace) -> int:
    settings = get_settings()
    store = _store(settings)
    index = read_index(ROOT / settings.legal.versions_index)
    act_id = args.act or settings.legal.act_id
    match = [v for v in index if v.act_id == act_id and v.version_label == args.version]
    if not match:
        log.error("%s has no version %s in the index", act_id, args.version)
        return 2
    on = match[0].effective_from
    changed = await store.changed_at(act_id, on)
    print(f"{act_id} v{args.version} ({on}): {len(changed)} sections changed")  # noqa: T201
    for section_id in changed:
        print(f"  s{section_id}")  # noqa: T201
    return 0


async def cmd_verify(args: argparse.Namespace) -> int:
    settings = get_settings()
    index_path = ROOT / settings.legal.versions_index
    if not index_path.is_file():
        log.error("no version index at %s; run ingest first", index_path)
        return 2
    index = read_index(index_path)
    problems = verify(index, raw_dir=ROOT / settings.legal.raw_dir)

    for act_id, group in by_instrument(index).items():
        gaps = missing_numbers(group)
        log.info(
            "%s: %d versions, %s - %s, %d gaps in the site's numbering",
            act_id,
            len(group),
            group[0].effective_from,
            group[-1].effective_from,
            len(gaps),
        )
    if not args.index_only:
        store = _store(settings)
        counts = await store.counts()
        log.info(
            "database: %d act_versions, %d act_sections, %d section_intervals",
            counts["act_versions"],
            counts["act_sections"],
            counts["section_intervals"],
        )
        stored = {(v.act_id, v.version_label) for v in await store.versions()}
        indexed = {(v.act_id, v.version_label) for v in index}
        for act_id, label in sorted(indexed - stored):
            problems.append(f"{act_id} v{label}: in versions.json but not in the database")

    for problem in problems:
        log.error("%s", problem)
    if problems:
        log.error("verify failed: %d problem(s)", len(problems))
        return 1
    log.info("verify OK")
    return 0


async def cmd_export(args: argparse.Namespace) -> int:
    """Write every section as JSONL, one file per instrument, for rulegen without a DB."""
    settings = get_settings()
    store = _store(settings)
    out = ROOT / args.out
    out.mkdir(parents=True, exist_ok=True)
    index = read_index(ROOT / settings.legal.versions_index)
    written = 0
    for act_id in sorted(by_instrument(index)):
        shas = await store.section_shas(act_id)
        if not shas:
            continue
        path = out / f"{act_id}.jsonl"
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            for version_label in sorted(shas):
                for section_id, text_sha in sorted(shas[version_label].items()):
                    handle.write(
                        json.dumps(
                            {
                                "act_id": act_id,
                                "version_label": version_label,
                                "section_id": section_id,
                                "text_sha": text_sha,
                            }
                        )
                        + "\n"
                    )
                    written += 1
        log.info("wrote %s", path)
    log.info("exported %d section rows", written)
    return 0


async def cmd_snapshot(args: argparse.Namespace) -> int:
    """Materialise the cited sections into data/sections_snapshot.jsonl (L6).

    `--offline` builds the rows from the DOCX files instead of the database (`snapshot.py`).
    """
    settings = get_settings()
    wanted = [s.strip() for s in args.sections.split(",") if s.strip()]
    act_id = args.act or settings.legal.act_id
    out = ROOT / "latch" / "legal" / "data" / "sections_snapshot.jsonl"
    if args.offline:
        cache = ROOT / args.cache if args.cache else None
        index = [v for v in read_index(ROOT / settings.legal.versions_index) if v.act_id == act_id]
        loaded = records_for(index, RawRecords(ROOT / settings.legal.raw_dir, cache))
        rows = snapshot_rows(index, lambda v: loaded[(v.act_id, v.version_label)], act_id, wanted)
    else:
        rows = await _snapshot_rows_from_db(settings, act_id, wanted)
    write_snapshot(rows, out)
    log.info("wrote %s (%d rows)", out, len(rows))
    return 0


async def _snapshot_rows_from_db(
    settings: Settings, act_id: str, wanted: Sequence[str]
) -> list[SnapshotRow]:
    store = _store(settings)
    rows: list[SnapshotRow] = []
    for interval in await store.intervals(act_id):
        if interval.section_id not in wanted:
            continue
        found = await store.section_at(act_id, interval.section_id, interval.valid_from)
        if found is None:
            continue
        section, _ = found
        rows.append(
            {
                "act_id": act_id,
                "section_id": section.section_id,
                "heading": section.heading,
                "body": section.body,
                "version_label": section.version_label,
                "valid_from": interval.valid_from.isoformat(),
                "valid_to": interval.valid_to.isoformat() if interval.valid_to else None,
                "text_sha": interval.text_sha,
            }
        )
    return rows


async def cmd_worklist(args: argparse.Namespace) -> int:
    """Regenerate the block in docs/LEGAL_REVIEW.md (L7)."""
    settings = get_settings()
    store = _store(settings)
    index = read_index(ROOT / settings.legal.versions_index)
    act_id = args.act or settings.legal.act_id
    group = [v for v in index if v.act_id == act_id]
    if not group:
        log.error("%s is not in the version index", act_id)
        return 2
    latest = group[-1]
    changed = await store.changed_at(act_id, latest.effective_from)
    rows: list[tuple[str, str]] = []
    for section_id in changed:
        found = await store.section_at(act_id, section_id, latest.effective_from)
        rows.append((section_id, found[0].heading if found else ""))
    blocks = [
        "## Pending rule values",
        worklist_mod.rules_worklist(),
        worklist_mod.changed_table(act_id, latest.version_label, latest.effective_from, rows),
    ]
    out = ROOT / "docs" / "LEGAL_REVIEW.md"
    worklist_mod.write(out, blocks)
    log.info("wrote %s (%d changed sections at v%s)", out, len(rows), latest.version_label)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m latch.legal")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("ingest", help="load act_versions + act_sections from data/legal/raw")
    p.add_argument(
        "--offline", action="store_true", help="accepted for compatibility; always offline"
    )
    p.add_argument(
        "--from",
        dest="from_version",
        type=int,
        default=None,
        help="skip versions numbered below this",
    )
    p.add_argument("--only", nargs="*", default=None, help="limit to these instrument ids")
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("derive", help="recompute section_intervals")
    p.set_defaults(func=cmd_derive)

    p = sub.add_parser("changed", help="sections whose text changed at a version")
    p.add_argument("--version", required=True, help="version label, e.g. 111")
    p.add_argument("--act", default=None)
    p.set_defaults(func=cmd_changed)

    p = sub.add_parser("verify", help="check versions.json, the files and the database")
    p.add_argument("--index-only", action="store_true", help="skip the database checks")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("export", help="write sections as JSONL for rulegen")
    p.add_argument("--out", default="rulegen/out/sections")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("worklist", help="regenerate the block in docs/LEGAL_REVIEW.md")
    p.add_argument("--act", default=None)
    p.set_defaults(func=cmd_worklist)

    p = sub.add_parser("snapshot", help="materialise cited sections to sections_snapshot.jsonl")
    p.add_argument("--sections", required=True, help="comma-separated section ids")
    p.add_argument("--act", default=None)
    p.add_argument("--offline", action="store_true", help="build from the DOCX files, no database")
    p.add_argument(
        "--cache",
        default="rulegen/out/sections",
        help="with --offline: reuse rulegen's per-version parse cache from this folder ('' = none)",
    )
    p.set_defaults(func=cmd_snapshot)

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s %(message)s",
    )

    async def run() -> int:
        try:
            result: int = await args.func(args)
            return result
        finally:
            await dispose_engines()

    return asyncio.run(run())


if __name__ == "__main__":
    sys.exit(main())
