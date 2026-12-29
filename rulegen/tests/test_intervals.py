"""RG3 stage 4 — collapsing per-date snapshots into the intervals a rule really has."""

from __future__ import annotations

import itertools
from datetime import date
from pathlib import Path

import pytest

from rulegen.corpus import Corpus, principal_acts, regulation_ids
from rulegen.discover import Snapshot, Target, discover_rule, load_targets
from rulegen.intervals import build_intervals, rta_version_on
from rulegen.tests.conftest import ACT, REG_NEW, FakeCorpus


def snap(
    on: str,
    shas: list[tuple[str, str, str]],
    *,
    commencing: dict[str, str] | None = None,
    candidates: tuple[str, ...] = (),
    rule_id: str = "r",
) -> Snapshot:
    return Snapshot(
        rule_id=rule_id,
        on=date.fromisoformat(on),
        versions={act: "001" for act, _, _ in shas},
        commencing=commencing or {},
        targets=tuple(
            Target(act_id=a, section_id=s, version_label="001", text_sha=h, via=("seed",))
            for a, s, h in shas
        ),
        unexpected_candidates=candidates,
    )


class TestCollapsing:
    def test_identical_fingerprints_collapse_into_one_interval(self, corpus: FakeCorpus) -> None:
        snaps = [
            snap("2011-01-01", [(ACT, "31", "aaa")]),
            snap("2012-01-01", [(ACT, "31", "aaa")]),
            snap("2013-01-01", [(ACT, "31", "aaa")]),
        ]
        [interval] = build_intervals(snaps, corpus)
        assert interval.start == date(2011, 1, 1)
        assert interval.end is None
        assert len(interval.dates) == 3

    def test_a_changed_sha_opens_a_new_interval(self, corpus: FakeCorpus) -> None:
        snaps = [
            snap("2011-01-01", [(ACT, "31", "aaa")]),
            snap("2015-01-01", [(ACT, "31", "bbb")]),
        ]
        first, second = build_intervals(snaps, corpus)
        assert (first.start, first.end) == (date(2011, 1, 1), date(2015, 1, 1))
        assert (second.start, second.end) == (date(2015, 1, 1), None)

    def test_end_is_exclusive_and_meets_the_next_start(self, corpus: FakeCorpus) -> None:
        snaps = [
            snap("2011-01-01", [(ACT, "31", "a")]),
            snap("2015-01-01", [(ACT, "31", "b")]),
            snap("2020-01-01", [(ACT, "31", "c")]),
        ]
        intervals = build_intervals(snaps, corpus)
        for earlier, later in itertools.pairwise(intervals):
            assert earlier.end == later.start

    def test_a_period_with_no_targets_is_its_own_no_source_interval(
        self, corpus: FakeCorpus
    ) -> None:
        snaps = [snap("2000-01-01", []), snap("2011-01-01", [(ACT, "31", "aaa")])]
        gap, live = build_intervals(snaps, corpus)
        assert gap.no_source and gap.targets == ()
        assert not live.no_source

    def test_an_empty_snapshot_list_gives_no_intervals(self, corpus: FakeCorpus) -> None:
        assert build_intervals([], corpus) == []

    def test_snapshots_are_sorted_before_collapsing(self, corpus: FakeCorpus) -> None:
        """Discovery walks a sorted grid, but a caller could hand them over in any order and a
        mis-sorted walk would invent boundaries that do not exist."""
        snaps = [
            snap("2015-01-01", [(ACT, "31", "b")]),
            snap("2011-01-01", [(ACT, "31", "a")]),
        ]
        intervals = build_intervals(snaps, corpus)
        assert [i.start for i in intervals] == [date(2011, 1, 1), date(2015, 1, 1)]


class TestBoundaryAttribution:
    def test_the_boundary_is_the_instrument_that_commenced_and_changed(
        self, corpus: FakeCorpus
    ) -> None:
        snaps = [
            snap("2011-01-01", [(ACT, "31", "a")], commencing={ACT: "001"}),
            snap("2021-03-29", [(ACT, "31", "b")], commencing={ACT: "002", REG_NEW: "001"}),
        ]
        _first, second = build_intervals(snaps, corpus)
        assert second.boundary is not None
        assert (second.boundary.act_id, second.boundary.version_label) == (ACT, "002")

    def test_a_regulation_can_be_the_boundary(self, corpus: FakeCorpus) -> None:
        """Most of the rent-increase rule's boundaries are regulation versions, not Act versions.
        A rule version has to be able to say that."""
        snaps = [
            snap("2011-01-01", [(ACT, "31", "a"), (REG_NEW, "17", "x")], commencing={ACT: "001"}),
            snap(
                "2021-03-29",
                [(ACT, "31", "a"), (REG_NEW, "17", "y")],
                commencing={REG_NEW: "001"},
            ),
        ]
        _first, second = build_intervals(snaps, corpus)
        assert second.boundary is not None
        assert second.boundary.act_id == REG_NEW

    def test_a_seed_instrument_wins_when_two_commence_the_same_day(
        self, corpus: FakeCorpus
    ) -> None:
        """rta1997vic v098 and rtr2021vic v001 both commence 2021-03-29. The choice has to be
        deterministic or the pack changes between runs (V13)."""
        snaps = [
            snap(
                "2021-03-29",
                [(ACT, "31", "a"), (REG_NEW, "17", "x")],
                commencing={ACT: "002", REG_NEW: "001"},
            ),
        ]
        [interval] = build_intervals(snaps, corpus, seed_instruments=[ACT])
        assert interval.boundary is not None
        assert interval.boundary.act_id == ACT

        [other] = build_intervals(snaps, corpus, seed_instruments=[REG_NEW])
        assert other.boundary is not None
        assert other.boundary.act_id == REG_NEW

    def test_no_boundary_when_nothing_commenced_that_day(self, corpus: FakeCorpus) -> None:
        snaps = [snap("2015-06-06", [(ACT, "31", "a")], commencing={})]
        [interval] = build_intervals(snaps, corpus)
        assert interval.boundary is None


class TestWarningsSurviveTheMerge:
    def test_candidates_are_unioned_across_the_merged_snapshots(self, corpus: FakeCorpus) -> None:
        """A section outside the source set changing is not a reason to split the rule, but it is
        a reason to withhold machine_verified — so the warning must not be lost in the merge."""
        snaps = [
            snap("2011-01-01", [(ACT, "31", "a")], candidates=("s40: Limit on rent in advance",)),
            snap("2012-01-01", [(ACT, "31", "a")], candidates=("s41: Something else",)),
        ]
        [interval] = build_intervals(snaps, corpus)
        assert interval.unexpected_candidates == (
            "s40: Limit on rent in advance",
            "s41: Something else",
        )


class TestActVersion:
    def test_the_act_version_in_force_is_looked_up_not_guessed(self, corpus: FakeCorpus) -> None:
        assert rta_version_on(corpus, date(2015, 1, 1), ACT) == 1
        assert rta_version_on(corpus, date(2022, 1, 1), ACT) == 2

    def test_a_date_with_no_version_in_force_raises(self, corpus: FakeCorpus) -> None:
        with pytest.raises(ValueError, match="no version in force"):
            rta_version_on(corpus, date(1990, 1, 1), ACT)


class TestRealCorpus:
    @pytest.mark.slow
    def test_the_four_rules_collapse_to_the_boundaries_the_law_actually_has(
        self, real_corpus: Corpus
    ) -> None:
        """140 commencement dates become a handful of intervals. The two the MVP depends on —
        the 2021 reform and the 60->90 day change — must be among them."""
        root = Path(__file__).resolve().parents[2]
        specs = load_targets(root / "rulegen" / "targets.yaml")
        regs = regulation_ids(root / "rulegen" / "sources.yaml")
        acts = principal_acts(root / "rulegen" / "sources.yaml")
        grid = real_corpus.commencement_dates()

        spec = specs["vic.rent_increase.notice_period"]
        snaps = discover_rule(
            spec, real_corpus, grid=grid, regulation_ids=regs, principal_acts=acts
        )
        intervals = build_intervals(snaps, real_corpus, seed_instruments=spec.seed_instruments)
        starts = {i.start for i in intervals if not i.no_source}
        assert date(2021, 3, 29) in starts  # the 2018 Amendment Act reforms
        assert date(2025, 11, 25) in starts  # 60 -> 90 days notice
        assert len(intervals) < 20, "140 dates should collapse to a handful, not stay 140"
