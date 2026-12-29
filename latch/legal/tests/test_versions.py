"""L2 — the version index and its offline verification."""

from __future__ import annotations

import hashlib
import itertools
import json
from datetime import UTC, date, datetime

import pytest

from latch.legal.versions import (
    PINNED,
    VersionIndexError,
    VersionMeta,
    by_instrument,
    close_intervals,
    in_force_on,
    missing_numbers,
    read_index,
    sort_versions,
    verify,
    verify_files,
    write_index,
)

RETRIEVED = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)


def v(
    label: str,
    frm: date,
    to: date | None = None,
    act_id: str = "rta1997vic",
    sha: str = "0" * 64,
) -> VersionMeta:
    return VersionMeta(
        act_id=act_id,
        version_label=label,
        effective_from=frm,
        effective_to=to,
        source_url=f"https://www.legislation.vic.gov.au/x/{label}",
        document_url=f"https://content.legislation.vic.gov.au/y/{label}.docx",
        sha256=sha,
        retrieved_at=RETRIEVED,
        filename=f"{act_id}/v{label}.docx",
    )


def real_act() -> list[VersionMeta]:
    """A small but faithful slice of the real index, including the two pinned dates."""
    return close_intervals(
        [
            v("079", date(2016, 6, 1)),
            v("079A", date(2016, 9, 30)),
            v("080", date(2016, 10, 20)),
            v("097", date(2021, 3, 28)),
            v("098", date(2021, 3, 29)),
            v("110", date(2025, 8, 6)),
            v("111", date(2025, 11, 25)),
            v("114", date(2026, 9, 9)),
        ]
    )


class TestVersionMeta:
    def test_version_no_is_the_numeric_part(self):
        assert v("098", date(2021, 3, 29)).version_no == 98
        assert v("010", date(1998, 7, 1)).version_no == 10

    def test_lettered_version_keeps_its_base_number(self):
        """Citation.act_version is typed int, so 079A cites as 79 — documented in DATA.md."""
        assert v("079A", date(2016, 9, 30)).version_no == 79

    def test_sort_key_puts_the_letter_after_its_number(self):
        assert v("079", date(2016, 6, 1)).sort_key < v("079A", date(2016, 9, 30)).sort_key
        assert v("079A", date(2016, 9, 30)).sort_key < v("080", date(2016, 10, 20)).sort_key

    def test_unparsable_label_raises(self):
        with pytest.raises(VersionIndexError):
            _ = v("draft", date(2020, 1, 1)).version_no

    def test_is_frozen(self):
        with pytest.raises(AttributeError):
            v("098", date(2021, 3, 29)).version_label = "099"  # type: ignore[misc]

    @pytest.mark.parametrize(
        ("on", "expected"),
        [
            (date(2021, 3, 28), False),  # the day before
            (date(2021, 3, 29), True),  # from is INCLUSIVE
            (date(2022, 1, 1), True),
            (date(2025, 11, 24), True),
            (date(2025, 11, 25), False),  # to is EXCLUSIVE
        ],
    )
    def test_covers_is_half_open(self, on, expected):
        version = v("098", date(2021, 3, 29), date(2025, 11, 25))
        assert version.covers(on) is expected

    def test_open_ended_version_covers_everything_after_it(self):
        assert v("114", date(2026, 9, 9), None).covers(date(2099, 1, 1))


class TestSortAndGroup:
    def test_numeric_not_lexical_order(self):
        versions = [
            v("100", date(2021, 7, 1)),
            v("010", date(1998, 7, 1)),
            v("099", date(2021, 6, 19)),
        ]
        assert [x.version_label for x in sort_versions(versions)] == ["010", "099", "100"]

    def test_groups_by_instrument(self):
        grouped = by_instrument(
            [
                v("001", date(2021, 3, 29), act_id="rtr2021vic"),
                v("098", date(2021, 3, 29)),
            ]
        )
        assert set(grouped) == {"rta1997vic", "rtr2021vic"}


class TestCloseIntervals:
    def test_each_version_ends_where_the_next_begins(self):
        closed = close_intervals(
            [
                v("098", date(2021, 3, 29)),
                v("111", date(2025, 11, 25)),
            ]
        )
        assert closed[0].effective_to == date(2025, 11, 25)

    def test_last_version_stays_open(self):
        assert close_intervals(real_act())[-1].effective_to is None

    def test_instruments_do_not_bleed_into_each_other(self):
        closed = close_intervals(
            [
                v("114", date(2026, 9, 9)),
                v("001", date(2021, 3, 29), act_id="rtr2021vic"),
                v("009", date(2026, 6, 30), act_id="rtr2021vic"),
            ]
        )
        last_rta = next(x for x in closed if x.act_id == "rta1997vic")
        assert last_rta.effective_to is None, "the Act's last version must not close on a reg"

    def test_is_idempotent(self):
        once = close_intervals(real_act())
        assert close_intervals(once) == once

    def test_leaves_no_gap_between_consecutive_versions(self):
        closed = close_intervals(real_act())
        for earlier, later in itertools.pairwise(closed):
            assert earlier.effective_to == later.effective_from


class TestMissingNumbers:
    def test_reports_the_sites_own_gaps(self):
        versions = [
            v("010", date(1998, 7, 1)),
            v("011", date(1999, 2, 1)),
            v("012", date(1999, 9, 1)),
            v("020", date(2000, 1, 13)),
        ]
        assert missing_numbers(versions) == [13, 14, 15, 16, 17, 18, 19]

    def test_no_gaps(self):
        assert missing_numbers([v("010", date(1998, 7, 1)), v("011", date(1999, 2, 1))]) == []

    def test_empty(self):
        assert missing_numbers([]) == []


class TestVerify:
    def test_a_faithful_index_passes(self):
        assert verify(real_act()) == []

    def test_gaps_in_numbering_are_not_errors(self):
        """010, 011, 012, 020 is what the site really publishes."""
        versions = close_intervals(
            [
                v("010", date(1998, 7, 1)),
                v("011", date(1999, 2, 1)),
                v("012", date(1999, 9, 1)),
                v("020", date(2000, 1, 13)),
            ]
        )
        assert verify(versions) == []

    def test_a_lettered_version_is_not_an_error(self):
        assert verify(real_act()) == []

    def test_catches_a_wrong_pinned_date(self):
        versions = close_intervals(
            [
                v("097", date(2021, 3, 28)),
                v("098", date(2021, 4, 1)),  # wrong: the reform is 29 March
                v("111", date(2025, 11, 25)),
            ]
        )
        problems = verify(versions)
        assert any("v098 commences 2021-04-01" in p for p in problems)
        assert any("raise it with the team" in p for p in problems)

    def test_catches_a_missing_pinned_version(self):
        versions = close_intervals([v("097", date(2021, 3, 28)), v("111", date(2025, 11, 25))])
        assert any("pinned version 098 is missing" in p for p in verify(versions))

    def test_pinned_dates_match_the_plan(self):
        assert PINNED["rta1997vic"]["098"] == date(2021, 3, 29)
        assert PINNED["rta1997vic"]["111"] == date(2025, 11, 25)

    def test_catches_non_increasing_dates(self):
        versions = [
            v("098", date(2021, 3, 29), date(2021, 3, 1)),
            v("099", date(2021, 3, 1), None),
        ]
        assert any("not after" in p for p in verify(versions))

    def test_catches_a_duplicate_version(self):
        versions = close_intervals([v("098", date(2021, 3, 29)), v("098", date(2021, 6, 1))])
        assert any("duplicate version 098" in p for p in verify(versions))

    def test_catches_a_hole_between_versions(self):
        versions = [
            v("098", date(2021, 3, 29), date(2021, 5, 1)),  # claims to end early
            v("111", date(2025, 11, 25), None),
        ]
        assert any("ends 2021-05-01" in p for p in verify(versions))

    def test_catches_an_open_ended_version_in_the_middle(self):
        versions = [v("098", date(2021, 3, 29), None), v("111", date(2025, 11, 25), None)]
        assert any("open-ended but not last" in p for p in verify(versions))

    def test_catches_a_closed_final_version(self):
        versions = [
            v("098", date(2021, 3, 29), date(2025, 11, 25)),
            v("111", date(2025, 11, 25), date(2026, 1, 1)),
        ]
        assert any("should be open-ended" in p for p in verify(versions))

    def test_each_instrument_is_checked_separately(self):
        versions = close_intervals(
            [
                *real_act(),
                v("001", date(2021, 3, 29), act_id="rtr2021vic"),
                v("002", date(2022, 6, 1), act_id="rtr2021vic"),
            ]
        )
        assert verify(versions) == []


class TestVerifyFiles:
    def test_passes_when_the_file_matches(self, tmp_path):
        body = b"a tiny docx stand-in"
        target = tmp_path / "rta1997vic" / "v098.docx"
        target.parent.mkdir(parents=True)
        target.write_bytes(body)
        version = v("098", date(2021, 3, 29), sha=hashlib.sha256(body).hexdigest())
        assert verify_files([version], tmp_path) == []

    def test_catches_a_missing_file(self, tmp_path):
        assert any("missing" in p for p in verify_files([v("098", date(2021, 3, 29))], tmp_path))

    def test_catches_a_changed_file(self, tmp_path):
        target = tmp_path / "rta1997vic" / "v098.docx"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"not what was indexed")
        problems = verify_files([v("098", date(2021, 3, 29))], tmp_path)
        assert any("sha256 mismatch" in p for p in problems)


class TestIndexRoundTrip:
    def test_write_then_read(self, tmp_path):
        path = tmp_path / "versions.json"
        write_index(real_act(), path)
        assert read_index(path) == close_intervals(real_act())

    def test_written_file_is_deterministic(self, tmp_path):
        a, b = tmp_path / "a.json", tmp_path / "b.json"
        write_index(real_act(), a)
        write_index(list(reversed(real_act())), b)
        assert a.read_text(encoding="utf-8") == b.read_text(encoding="utf-8")

    def test_json_shape(self, tmp_path):
        path = tmp_path / "versions.json"
        write_index(real_act(), path)
        entry = json.loads(path.read_text(encoding="utf-8"))[0]
        assert set(entry) == {
            "act_id",
            "version_label",
            "version_no",
            "effective_from",
            "effective_to",
            "source_url",
            "document_url",
            "sha256",
            "retrieved_at",
            "filename",
        }

    def test_dates_are_iso_strings(self, tmp_path):
        path = tmp_path / "versions.json"
        write_index(real_act(), path)
        entries = json.loads(path.read_text(encoding="utf-8"))
        assert entries[0]["effective_from"] == "2016-06-01"
        assert entries[-1]["effective_to"] is None


class TestInForceOn:
    def test_finds_the_version_in_force(self):
        found = in_force_on(real_act(), "rta1997vic", date(2024, 3, 1))
        assert found is not None and found.version_label == "098"

    def test_boundary_day_belongs_to_the_new_version(self):
        found = in_force_on(real_act(), "rta1997vic", date(2025, 11, 25))
        assert found is not None and found.version_label == "111"

    def test_before_the_index_starts(self):
        assert in_force_on(real_act(), "rta1997vic", date(1990, 1, 1)) is None

    def test_unknown_instrument(self):
        assert in_force_on(real_act(), "nope", date(2024, 3, 1)) is None

    def test_exactly_one_version_is_in_force_on_any_day(self):
        versions = real_act()
        for day in (date(2016, 7, 1), date(2021, 3, 29), date(2024, 3, 1), date(2026, 12, 1)):
            matches = [x for x in versions if x.act_id == "rta1997vic" and x.covers(day)]
            assert len(matches) == 1, f"{day}: {[m.version_label for m in matches]}"


def test_an_information_notice_is_not_the_instrument(tmp_path):
    """P9.3: the site's notice for a PDF-only version must never be indexed as the Act."""
    import docx  # noqa: PLC0415

    from latch.legal.versions import is_information_notice  # noqa: PLC0415

    notice, act = tmp_path / "notice.docx", tmp_path / "act.docx"
    d = docx.Document()
    d.add_paragraph("Information Notice")
    d.add_paragraph("Interpretation of Legislation Act 1984, version 051")
    d.save(str(notice))
    d = docx.Document()
    d.add_paragraph("Interpretation of Legislation Act 1984")
    d.add_paragraph("Version incorporating amendments as at 1 January 2011")
    d.save(str(act))
    assert is_information_notice(notice)
    assert not is_information_notice(act)
    assert not is_information_notice(tmp_path / "v010.pdf")
