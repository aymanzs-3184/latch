"""RG1 — version discovery, document selection and sources.csv.

The HTML fixtures are trimmed copies of real pages from legislation.vic.gov.au captured
2026-10-01, so the parser is tested against the markup it actually has to survive.
"""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import pytest

from rulegen.acquire import (
    FetchedVersion,
    Source,
    VersionLink,
    load_sources,
    parse_date,
    parse_version_list,
    pick_documents,
    version_sort_key_str,
    write_sources_csv,
)

ROOT = Path(__file__).resolve().parents[2]

# --- fixtures: the shapes of markup that matter -----------------------------------

VERSION_LIST_HTML = """
<ul class="lgs-version-history__version-list">
  <li class="lgs-version-history__version-list-item">
    <a href="/in-force/acts/residential-tenancies-act-1997/114">
      <span class="lgs-version-history__columns-date">9 Sep 2026</span>
      <span class="lgs-version-history__columns-version">114</span>
      <span class="lgs-version-history__columns-status">In force</span></a></li>
  <li class="lgs-version-history__version-list-item">
    <a href="/in-force/acts/residential-tenancies-act-1997/098">
      <span class="lgs-version-history__columns-date">29 Mar 2021</span>
      <span class="lgs-version-history__columns-version">098</span>
      <span class="lgs-version-history__columns-status">Superseded</span></a></li>
  <li class="lgs-version-history__version-list-item">
    <a href="/in-force/acts/residential-tenancies-act-1997/079A">
      <span class="lgs-version-history__columns-date">30 Sep 2016</span>
      <span class="lgs-version-history__columns-version">079A</span>
      <span class="lgs-version-history__columns-status">Superseded</span></a></li>
  <li class="lgs-version-history__version-list-item">
    <a href="/in-force/acts/residential-tenancies-act-1997/010">
      <span class="lgs-version-history__columns-date">1 July 1998</span>
      <span class="lgs-version-history__columns-version">010</span>
      <span class="lgs-version-history__columns-status">Superseded</span></a></li>
</ul>
"""

# A modern version page: the authorised PDF is listed first, then the DOCX.
MODERN_PAGE = """
<a href="https://content.legislation.vic.gov.au/f/97-109aa114-authorised.pdf">PDF</a>
<a href="https://content.legislation.vic.gov.au/sites/default/files/2026-09/97-109a114.docx">DOCX</a>
"""

# An older IOLA page: the Act is PDF-only, and the ONLY .docx is an information notice,
# listed between the two PDFs. Taking the first .docx here yields an 11 KB notice.
NOTICE_PAGE = """
<a href="https://content.legislation.vic.gov.au/f/621e_84-10096a054.pdf">Act PDF</a>
<a href="https://content.legislation.vic.gov.au/f/15bc_84-10096ac.054.DOCX">Notice</a>
<a href="https://content.legislation.vic.gov.au/f/9e93_84-10096ac.054.pdf">Notice PDF</a>
"""


class TestParseDate:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("29 Mar 2021", date(2021, 3, 29)),
            ("1 July 1998", date(1998, 7, 1)),  # the site mixes short and long month names
            ("25 Nov 2025", date(2025, 11, 25)),
            ("30 June 2026", date(2026, 6, 30)),
        ],
    )
    def test_both_month_spellings(self, text: str, expected: date) -> None:
        assert parse_date(text) == expected

    @pytest.mark.parametrize("text", ["", "   ", "not a date", "2021-03-29"])
    def test_unparsable_is_none(self, text: str) -> None:
        assert parse_date(text) is None


class TestParseVersionList:
    def test_reads_every_row(self) -> None:
        rows = parse_version_list(VERSION_LIST_HTML, "https://www.legislation.vic.gov.au/x")
        assert [r[0] for r in rows] == ["010", "079A", "098", "114"]

    def test_sorted_numerically_with_the_letter_after_its_number(self) -> None:
        html = VERSION_LIST_HTML.replace(">079A<", ">079<", 1)  # a plain 079 row too
        rows = parse_version_list(html, "https://www.legislation.vic.gov.au/x")
        versions = [r[0] for r in rows]
        assert versions.index("079") < versions.index("098")

    def test_dates_and_status(self) -> None:
        rows = parse_version_list(VERSION_LIST_HTML, "https://www.legislation.vic.gov.au/x")
        by_version = {r[0]: r for r in rows}
        assert by_version["098"][1] == date(2021, 3, 29)
        assert by_version["114"][2] == "In force"
        assert by_version["010"][1] == date(1998, 7, 1)

    def test_links_are_absolute(self) -> None:
        rows = parse_version_list(VERSION_LIST_HTML, "https://www.legislation.vic.gov.au/x")
        assert all(r[3].startswith("https://www.legislation.vic.gov.au/") for r in rows)

    def test_a_page_with_no_version_history_yields_nothing(self) -> None:
        assert parse_version_list("<p>as made</p>", "https://x/y") == []

    def test_unrecognised_version_labels_are_skipped(self) -> None:
        html = VERSION_LIST_HTML.replace(">114<", ">draft<", 1)
        rows = parse_version_list(html, "https://x/y")
        assert "draft" not in [r[0] for r in rows]
        assert len(rows) == 3


class TestPickDocuments:
    def test_modern_page_takes_the_docx(self) -> None:
        docx, pdf = pick_documents(MODERN_PAGE, "https://x/y")
        assert docx is not None and docx.endswith("97-109a114.docx")
        assert pdf is not None and pdf.endswith("97-109aa114-authorised.pdf")

    def test_information_notice_is_never_chosen(self) -> None:
        """The regression that cost 25 wrong files: `…ac.054.DOCX` is not the Act."""
        docx, pdf = pick_documents(NOTICE_PAGE, "https://x/y")
        assert docx is None, "an information notice must not be taken as the instrument"
        assert pdf is not None and pdf.endswith("84-10096a054.pdf")

    def test_uppercase_extensions(self) -> None:
        html = '<a href="https://c/x/84-10096a134.DOCX">d</a>'
        docx, _ = pick_documents(html, "https://x/y")
        assert docx is not None and docx.endswith(".DOCX")

    def test_relative_links_are_resolved(self) -> None:
        docx, _ = pick_documents('<a href="/files/a098.docx">d</a>', "https://www.x.au/page")
        assert docx == "https://www.x.au/files/a098.docx"

    def test_no_documents_at_all(self) -> None:
        assert pick_documents("<p>nothing here</p>", "https://x/y") == (None, None)

    def test_query_strings_do_not_confuse_the_suffix_test(self) -> None:
        docx, _ = pick_documents('<a href="/f/a098.docx?download=1">d</a>', "https://x/y")
        assert docx is not None and ".docx" in docx


class TestVersionSortKey:
    def test_orders_numerically_not_lexically(self) -> None:
        versions = ["010", "100", "079", "079A", "098", "114"]
        assert sorted(versions, key=version_sort_key_str) == [
            "010",
            "079",
            "079A",
            "098",
            "100",
            "114",
        ]

    def test_lettered_version_follows_its_number(self) -> None:
        assert version_sort_key_str("079") < version_sort_key_str("079A")


class TestLoadSources:
    def test_reads_the_real_sources_yaml(self) -> None:
        sources = load_sources(ROOT / "rulegen" / "sources.yaml")
        ids = [s.instrument_id for s in sources]
        assert "rta1997vic" in ids
        assert "rtr2021vic" in ids  # reg 17, the bond threshold
        assert "iola1984vic" in ids
        assert len(ids) == len(set(ids)), "instrument ids must be unique"

    def test_every_source_is_tier_1_primary_law(self) -> None:
        for s in load_sources(ROOT / "rulegen" / "sources.yaml"):
            assert s.tier == 1, f"{s.instrument_id}: only Tier 1 may supply values"
            assert s.index_url.startswith("https://")


class TestVersionLink:
    def test_prefers_docx_over_pdf(self) -> None:
        link = VersionLink("098", date(2021, 3, 29), "Superseded", "p", "d.docx", "p.pdf")
        assert link.best_url == "d.docx"
        assert link.suffix == "docx"

    def test_falls_back_to_pdf(self) -> None:
        link = VersionLink("010", date(1998, 7, 1), "Superseded", "p", None, "p.pdf")
        assert link.best_url == "p.pdf"
        assert link.suffix == "pdf"

    def test_no_document_at_all(self) -> None:
        assert VersionLink("1", None, "", "p", None, None).best_url is None


class TestWriteSourcesCsv:
    def _fetched(
        self,
        version: str = "098",
        filename: str = "rta1997vic/v098.docx",
        instrument_id: str = "rta1997vic",
        effective_from: date | None = date(2021, 3, 29),
    ) -> FetchedVersion:
        return FetchedVersion(
            instrument_id=instrument_id,
            kind="act",
            version=version,
            effective_from=effective_from,
            source_url="https://www.legislation.vic.gov.au/.../098",
            document_url="https://content.../97-109a098.docx",
            filename=filename,
            sha256="a" * 64,
            bytes=771_000,
            downloaded=True,
        )

    def test_header_matches_the_plan(self, tmp_path: Path) -> None:
        out = tmp_path / "sources.csv"
        write_sources_csv([self._fetched()], out)
        header = next(csv.reader(out.read_text(encoding="utf-8").splitlines()))
        assert header == [
            "instrument_id",
            "kind",
            "version_no",
            "effective_from",
            "source_url",
            "filename",
            "notes",
        ]

    def test_row_contents(self, tmp_path: Path) -> None:
        out = tmp_path / "sources.csv"
        write_sources_csv([self._fetched()], out)
        row = next(csv.DictReader(out.read_text(encoding="utf-8").splitlines()))
        assert row["version_no"] == "098"
        assert row["effective_from"] == "2021-03-29"
        assert row["filename"] == "rta1997vic/v098.docx"
        assert row["notes"] == "sha256=" + "a" * 64

    def test_sorted_and_stable_across_runs(self, tmp_path: Path) -> None:
        rows = [
            self._fetched(version="114", filename="rta1997vic/v114.docx"),
            self._fetched(version="079A", filename="rta1997vic/v079A.docx"),
            self._fetched(
                instrument_id="rtr2021vic", version="001", filename="rtr2021vic/v001.docx"
            ),
            self._fetched(version="010", filename="rta1997vic/v010.pdf"),
        ]
        first, second = tmp_path / "a.csv", tmp_path / "b.csv"
        write_sources_csv(rows, first)
        write_sources_csv(list(reversed(rows)), second)
        assert first.read_text(encoding="utf-8") == second.read_text(encoding="utf-8")
        versions = [r["version_no"] for r in csv.DictReader(first.read_text().splitlines())]
        assert versions == ["010", "079A", "114", "001"]  # by instrument, then version

    def test_as_made_version_has_an_empty_date(self, tmp_path: Path) -> None:
        out = tmp_path / "sources.csv"
        write_sources_csv([self._fetched(effective_from=None)], out)
        row = next(csv.DictReader(out.read_text(encoding="utf-8").splitlines()))
        assert row["effective_from"] == ""


class TestSource:
    def test_is_frozen(self) -> None:
        s = Source("rta1997vic", "act", 1, "RTA", "https://x")
        with pytest.raises(AttributeError):
            s.instrument_id = "other"  # type: ignore[misc]
