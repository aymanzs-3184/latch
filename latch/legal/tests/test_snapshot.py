"""L6 — the offline snapshot builds the same rows as the database path (P7.1)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from latch.legal.extract_pdf import records_for
from latch.legal.extract_sections import SectionRecord
from latch.legal.snapshot import RawRecords, snapshot_rows
from latch.legal.versions import VersionMeta, close_intervals, read_index

ROOT = Path(__file__).resolve().parents[3]
SNAPSHOT = ROOT / "latch" / "legal" / "data" / "sections_snapshot.jsonl"
RAW = ROOT / "data" / "legal" / "raw"


def v(label: str, frm: date, suffix: str = "docx") -> VersionMeta:
    return VersionMeta(
        act_id="rta1997vic",
        version_label=label,
        effective_from=frm,
        effective_to=None,
        source_url="u",
        document_url="d",
        sha256="0" * 64,
        retrieved_at=datetime(2026, 10, 1, tzinfo=UTC),
        filename=f"rta1997vic/v{label}.{suffix}",
    )


VERSIONS = close_intervals(
    [v("090", date(2020, 3, 2)), v("092", date(2020, 4, 25)), v("097", date(2021, 3, 28))]
)
TEXT = {
    "090": [SectionRecord("44", "Rent increases", "old")],
    "092": [SectionRecord("44", "Rent increases", "old"), SectionRecord("539", "Freeze", "no")],
    "097": [SectionRecord("44", "Rent increases", "new")],
}


def test_rows_follow_intervals_and_quote_the_first_version_of_each_wording() -> None:
    rows = snapshot_rows(VERSIONS, lambda m: TEXT[m.version_label], "rta1997vic", ["44", "539"])
    assert [
        (r["section_id"], r["version_label"], r["valid_from"], r["valid_to"]) for r in rows
    ] == [
        ("44", "090", "2020-03-02", "2021-03-28"),
        ("44", "097", "2021-03-28", None),
        ("539", "092", "2020-04-25", "2021-03-28"),  # inserted at v092, gone (repealed) at v097
    ]
    assert rows[1]["body"] == "new"


def test_unwanted_sections_and_other_instruments_are_left_out() -> None:
    rows = snapshot_rows(VERSIONS, lambda m: TEXT[m.version_label], "rta1997vic", ["539"])
    assert {r["section_id"] for r in rows} == {"539"}
    assert snapshot_rows(VERSIONS, lambda m: TEXT[m.version_label], "rtr2021vic", ["539"]) == []


def test_a_missing_raw_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        RawRecords(tmp_path)(v("054", date(2010, 1, 1), suffix="pdf"))


@pytest.mark.slow
def test_offline_rows_equal_the_committed_snapshot() -> None:
    """The committed snapshot (first built from Postgres) is reproduced from the DOCX files."""
    if not RAW.is_dir():
        pytest.skip("data/legal/raw is not on this machine")
    committed = [json.loads(line) for line in SNAPSHOT.read_text(encoding="utf-8").splitlines()]
    wanted = sorted({row["section_id"] for row in committed})
    index = read_index(ROOT / "latch" / "legal" / "data" / "versions.json")
    index = [v for v in index if v.act_id == "rta1997vic"]
    loaded = records_for(index, RawRecords(RAW, ROOT / "rulegen" / "out" / "sections"))
    rows = snapshot_rows(index, lambda v: loaded[(v.act_id, v.version_label)], "rta1997vic", wanted)
    assert rows == committed
