"""L6 — `sections_snapshot.jsonl` built straight from the raw files, with no database.

`python -m latch.legal snapshot` normally reads the `legal` tables. `--offline` builds the same
rows from `data/legal/raw` with the code `ingest` + `derive` run (`extract_sections`, the PDF
fallback with bridging, `build_intervals`), so the two paths agree row for row
(`test_snapshot.py` checks it against the committed file). It needs only the raw files, which
is what lets the snapshot gain a section (s 539, P7.1) on a machine without Postgres.

Parsing a version of the Act takes ~20 s. rulegen keeps a parse cache per version under
`rulegen/out/sections/<act_id>/<version_label>.json`; when `cache_dir` points at it, an entry
whose `file_sha256` and `parser_version` match is reused instead of re-parsing. The cache is
only read, never written, and it is the same parser's output, so this changes speed, not rows.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path

from latch.legal.diff import build_intervals
from latch.legal.extract_pdf import extract_sections_pdf
from latch.legal.extract_sections import PARSER_VERSION, SectionRecord, extract_sections
from latch.legal.versions import VersionMeta, sort_versions

log = logging.getLogger(__name__)

SnapshotRow = dict[str, str | None]


def snapshot_rows(
    versions: Sequence[VersionMeta],
    records: Callable[[VersionMeta], Sequence[SectionRecord]],
    act_id: str,
    wanted: Iterable[str],
) -> list[SnapshotRow]:
    """One row per interval of each wanted section, in (section_id, valid_from) order.

    `records(version)` returns that version's parsed sections. A row carries the text of the
    version where its wording first appeared — the same row `SqlCitationResolver` returns,
    because the database joins an interval to `act_sections` on `first_ver`.
    """
    wanted_ids = set(wanted)
    group = [v for v in sort_versions(versions) if v.act_id == act_id]
    texts: dict[tuple[str, str], SectionRecord] = {}
    shas: dict[str, dict[str, str]] = {}
    for version in group:
        present = {r.section_id: r for r in records(version)}
        shas[version.version_label] = {sid: r.text_sha for sid, r in present.items()}
        for sid in wanted_ids & present.keys():
            texts[(version.version_label, sid)] = present[sid]
    rows: list[SnapshotRow] = []
    for interval in build_intervals(group, shas):
        if interval.section_id not in wanted_ids:
            continue
        section = texts[(interval.first_ver, interval.section_id)]
        rows.append(
            {
                "act_id": act_id,
                "section_id": interval.section_id,
                "heading": section.heading,
                "body": section.body,
                "version_label": interval.first_ver,
                "valid_from": interval.valid_from.isoformat(),
                "valid_to": interval.valid_to.isoformat() if interval.valid_to else None,
                "text_sha": interval.text_sha,
            }
        )
    return rows


class RawRecords:
    """One version's sections from `data/legal/raw`: the DOCX (or rulegen's cached parse of it,
    matched by file sha256 and parser version), or the PDF fallback for a PDF-only version.

    Wrap it in `extract_pdf.records_for` to bridge the PDF versions, as `ingest` does.
    """

    def __init__(self, raw_dir: Path, cache_dir: Path | None = None) -> None:
        self._raw_dir = raw_dir
        self._cache_dir = cache_dir

    def __call__(self, version: VersionMeta) -> list[SectionRecord]:
        path = self._raw_dir / version.filename
        if not path.is_file():
            raise FileNotFoundError(f"{version.act_id} v{version.version_label}: {path}")
        if path.suffix.lower() == ".pdf":
            return extract_sections_pdf(path)
        cached = self._cached(version, hashlib.sha256(path.read_bytes()).hexdigest())
        if cached is not None:
            return cached
        log.info("parsing %s v%s", version.act_id, version.version_label)
        return extract_sections(path)

    def _cached(self, version: VersionMeta, file_sha: str) -> list[SectionRecord] | None:
        if self._cache_dir is None:
            return None
        entry = self._cache_dir / version.act_id / f"{version.version_label}.json"
        if not entry.is_file():
            return None
        try:
            payload: Mapping[str, object] = json.loads(entry.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        sections = payload.get("sections")
        if (
            payload.get("file_sha256") != file_sha
            or payload.get("parser_version") != PARSER_VERSION
            or not isinstance(sections, list)
        ):
            return None
        return [
            SectionRecord(
                section_id=str(row["section_id"]),
                heading=str(row["heading"]),
                body=str(row["body"]),
            )
            for row in sections
        ]


def write_snapshot(rows: Sequence[SnapshotRow], out: Path) -> None:
    """Write rows as JSONL, LF line endings, non-ASCII kept (the committed file's format)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


__all__ = ["RawRecords", "SnapshotRow", "snapshot_rows", "write_snapshot"]
