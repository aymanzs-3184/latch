"""L4 — interval building, including the hypothesis properties legal.md asks for."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from latch.legal.diff import (
    Interval,
    build_intervals,
    changed_at,
    coverage_problems,
    sha_on,
)
from latch.legal.versions import VersionMeta, close_intervals

RETRIEVED = datetime(2026, 10, 1, tzinfo=UTC)


def v(label: str, frm: date, act_id: str = "rta1997vic") -> VersionMeta:
    return VersionMeta(
        act_id=act_id,
        version_label=label,
        effective_from=frm,
        effective_to=None,
        source_url="u",
        document_url="d",
        sha256="0" * 64,
        retrieved_at=RETRIEVED,
        filename=f"{act_id}/v{label}.docx",
    )


VERSIONS = close_intervals(
    [
        v("097", date(2021, 3, 28)),
        v("098", date(2021, 3, 29)),
        v("111", date(2025, 11, 25)),
        v("114", date(2026, 9, 9)),
    ]
)


class TestBuildIntervals:
    def test_an_unchanged_section_is_one_open_interval(self):
        shas = {label: {"31": "aaa"} for label in ("097", "098", "111", "114")}
        [interval] = build_intervals(VERSIONS, shas)
        assert interval.valid_from == date(2021, 3, 28)
        assert interval.valid_to is None
        assert (interval.first_ver, interval.last_ver) == ("097", "114")

    def test_a_reworded_section_splits(self):
        """s44's notice period went 60 -> 90 days at v111."""
        shas = {
            "097": {"44": "sixty"},
            "098": {"44": "sixty"},
            "111": {"44": "ninety"},
            "114": {"44": "ninety"},
        }
        first, second = build_intervals(VERSIONS, shas)
        assert first.valid_from == date(2021, 3, 28)
        assert first.valid_to == date(2025, 11, 25)  # closes where the next starts
        assert first.last_ver == "098"
        assert second.valid_from == date(2025, 11, 25)
        assert second.valid_to is None
        assert second.first_ver == "111"

    def test_a_repealed_section_closes(self):
        shas = {"097": {"32": "x"}, "098": {"32": "x"}, "111": {}, "114": {}}
        [interval] = build_intervals(VERSIONS, shas)
        assert interval.valid_to == date(2025, 11, 25)

    def test_a_section_inserted_later_starts_later(self):
        shas = {"097": {}, "098": {"3A": "new"}, "111": {"3A": "new"}, "114": {"3A": "new"}}
        [interval] = build_intervals(VERSIONS, shas)
        assert interval.valid_from == date(2021, 3, 29)
        assert interval.valid_to is None

    def test_a_section_that_returns_gets_a_second_interval(self):
        shas = {"097": {"32": "x"}, "098": {}, "111": {"32": "x"}, "114": {"32": "x"}}
        first, second = build_intervals(VERSIONS, shas)
        assert (first.valid_from, first.valid_to) == (date(2021, 3, 28), date(2021, 3, 29))
        assert (second.valid_from, second.valid_to) == (date(2025, 11, 25), None)

    def test_instruments_are_independent(self):
        """Reg 17 and section 17 are different provisions."""
        versions = close_intervals(
            [
                v("098", date(2021, 3, 29)),
                v("001", date(2021, 3, 29), act_id="rtr2021vic"),
                v("002", date(2022, 6, 1), act_id="rtr2021vic"),
            ]
        )
        shas = {"098": {"17": "act-text"}, "001": {"17": "reg-900"}, "002": {"17": "reg-900"}}
        intervals = build_intervals(versions, shas)
        acts = {i.act_id: i for i in intervals}
        assert acts["rta1997vic"].text_sha == "act-text"
        assert acts["rtr2021vic"].text_sha == "reg-900"

    def test_sorted_by_section_then_date(self):
        shas = {
            "097": {"44": "a", "31": "b"},
            "098": {"44": "c", "31": "b"},
            "111": {"44": "c", "31": "b"},
            "114": {"44": "c", "31": "b"},
        }
        intervals = build_intervals(VERSIONS, shas)
        assert [(i.section_id, i.valid_from) for i in intervals] == sorted(
            (i.section_id, i.valid_from) for i in intervals
        )

    def test_a_missing_version_in_shas_is_treated_as_empty(self):
        shas = {"097": {"31": "x"}}
        [interval] = build_intervals(VERSIONS, shas)
        assert interval.valid_to == date(2021, 3, 29)

    def test_no_versions(self):
        assert build_intervals([], {}) == []


class TestChangedAt:
    def test_lists_sections_that_changed_at_a_boundary(self):
        shas = {
            "097": {"44": "a", "31": "b"},
            "098": {"44": "c", "31": "b"},
            "111": {"44": "c", "31": "b"},
            "114": {"44": "c", "31": "b"},
        }
        intervals = build_intervals(VERSIONS, shas)
        assert changed_at(intervals, "rta1997vic", date(2021, 3, 29)) == ["44"]

    def test_nothing_changed(self):
        shas = {label: {"31": "same"} for label in ("097", "098", "111", "114")}
        intervals = build_intervals(VERSIONS, shas)
        assert changed_at(intervals, "rta1997vic", date(2025, 11, 25)) == []


class TestShaOn:
    def test_returns_the_text_in_force(self):
        shas = {
            "097": {"44": "sixty"},
            "098": {"44": "sixty"},
            "111": {"44": "ninety"},
            "114": {"44": "ninety"},
        }
        intervals = build_intervals(VERSIONS, shas)
        assert sha_on(intervals, "rta1997vic", "44", date(2024, 3, 1)) == "sixty"
        assert sha_on(intervals, "rta1997vic", "44", date(2026, 1, 1)) == "ninety"

    def test_boundary_day_belongs_to_the_new_text(self):
        shas = {
            "097": {"44": "sixty"},
            "098": {"44": "sixty"},
            "111": {"44": "ninety"},
            "114": {"44": "ninety"},
        }
        intervals = build_intervals(VERSIONS, shas)
        assert sha_on(intervals, "rta1997vic", "44", date(2025, 11, 24)) == "sixty"
        assert sha_on(intervals, "rta1997vic", "44", date(2025, 11, 25)) == "ninety"

    def test_before_the_section_existed(self):
        shas = {"097": {}, "098": {"3A": "x"}, "111": {"3A": "x"}, "114": {"3A": "x"}}
        intervals = build_intervals(VERSIONS, shas)
        assert sha_on(intervals, "rta1997vic", "3A", date(2021, 3, 28)) is None

    def test_unknown_section(self):
        intervals = build_intervals(VERSIONS, {"097": {"31": "x"}})
        assert sha_on(intervals, "rta1997vic", "999", date(2024, 1, 1)) is None


class TestCoverageProblems:
    def test_well_formed_intervals_are_clean(self):
        shas = {"097": {"44": "a"}, "098": {"44": "b"}, "111": {"44": "c"}, "114": {"44": "c"}}
        assert coverage_problems(build_intervals(VERSIONS, shas)) == []

    def test_detects_an_overlap(self):
        bad = [
            Interval("a", "31", "x", date(2021, 1, 1), date(2022, 1, 1), "1", "1"),
            Interval("a", "31", "y", date(2021, 6, 1), None, "2", "2"),
        ]
        assert any("overlap" in p for p in coverage_problems(bad))

    def test_detects_an_interval_that_ends_before_it_starts(self):
        bad = [Interval("a", "31", "x", date(2022, 1, 1), date(2021, 1, 1), "1", "1")]
        assert any("on or before it starts" in p for p in coverage_problems(bad))

    def test_detects_an_open_interval_followed_by_another(self):
        bad = [
            Interval("a", "31", "x", date(2021, 1, 1), None, "1", "1"),
            Interval("a", "31", "y", date(2022, 1, 1), None, "2", "2"),
        ]
        assert any("open interval" in p for p in coverage_problems(bad))


# --- hypothesis properties (docs/plans/legal.md "Property tests") ------------------

version_count = st.integers(min_value=1, max_value=8)
sha_choice = st.sampled_from(["a", "b", "c"])


@st.composite
def histories(draw):
    """A random version history plus a random per-version sha for one section."""
    n = draw(version_count)
    start = date(2000, 1, 1)
    versions = close_intervals(
        [v(f"{i + 1:03d}", start + timedelta(days=400 * i)) for i in range(n)]
    )
    shas: dict[str, dict[str, str]] = {}
    for version in versions:
        present = draw(st.booleans()) if version is not versions[0] else True
        shas[version.version_label] = {"31": draw(sha_choice)} if present else {}
    return versions, shas


class TestProperties:
    @given(histories())
    @settings(max_examples=120, deadline=None)
    def test_intervals_never_overlap_and_are_sorted(self, history):
        versions, shas = history
        intervals = build_intervals(versions, shas)
        assert coverage_problems(intervals) == []
        assert [i.valid_from for i in intervals] == sorted(i.valid_from for i in intervals)

    @given(histories())
    @settings(max_examples=120, deadline=None)
    def test_lookup_agrees_with_the_per_version_table(self, history):
        """For every version date, the interval lookup returns that version's own sha."""
        versions, shas = history
        intervals = build_intervals(versions, shas)
        for version in versions:
            expected = shas[version.version_label].get("31")
            assert sha_on(intervals, "rta1997vic", "31", version.effective_from) == expected

    @given(st.integers(min_value=1, max_value=8))
    @settings(max_examples=50, deadline=None)
    def test_a_section_that_never_changes_is_one_open_interval(self, n):
        start = date(2000, 1, 1)
        versions = close_intervals(
            [v(f"{i + 1:03d}", start + timedelta(days=400 * i)) for i in range(n)]
        )
        shas = {ver.version_label: {"31": "same"} for ver in versions}
        [interval] = build_intervals(versions, shas)
        assert interval.valid_to is None
        assert interval.valid_from == versions[0].effective_from

    @given(histories())
    @settings(max_examples=80, deadline=None)
    def test_every_interval_is_backed_by_a_real_version(self, history):
        versions, shas = history
        labels = {ver.version_label for ver in versions}
        for interval in build_intervals(versions, shas):
            assert interval.first_ver in labels
            assert interval.last_ver in labels


@pytest.mark.parametrize("on", [date(2021, 3, 28), date(2021, 3, 29), date(2025, 11, 25)])
def test_exactly_one_interval_covers_any_date_a_section_exists(on):
    shas = {"097": {"44": "a"}, "098": {"44": "b"}, "111": {"44": "c"}, "114": {"44": "c"}}
    intervals = build_intervals(VERSIONS, shas)
    covering = [i for i in intervals if i.section_id == "44" and i.covers(on)]
    assert len(covering) == 1
