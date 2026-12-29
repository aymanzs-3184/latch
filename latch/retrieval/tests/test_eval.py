"""RT4 — the evaluation set and its metrics (no database, no model)."""

from __future__ import annotations

from datetime import date

import pytest

from latch.retrieval.eval import run_eval
from latch.retrieval.eval.run_eval import Outcome, Query, Scores, first_relevant

REFORM = date(2021, 3, 29)  # the parties were renamed on this day


@pytest.fixture(scope="module")
def queries() -> list[Query]:
    return run_eval.load_queries()


class TestQuerySet:
    def test_at_least_sixty_hand_written_queries_with_unique_ids(
        self, queries: list[Query]
    ) -> None:
        assert len(queries) >= 60
        assert len({q.id for q in queries}) == len(queries)

    def test_every_query_has_a_date_and_a_relevant_section(self, queries: list[Query]) -> None:
        """`date`, not `on`: YAML 1.1 parses an `on:` key as the boolean true."""
        for q in queries:
            assert isinstance(q.on, date), q.id
            assert q.relevant and q.query.strip(), q.id

    def test_the_era_label_matches_the_date(self, queries: list[Query]) -> None:
        for q in queries:
            assert q.era == ("pre_2021" if q.on < REFORM else "post_2021"), q.id

    def test_both_eras_and_both_vocabularies_are_covered(self, queries: list[Query]) -> None:
        """Including the hard case: old words ("landlord") for the new law."""
        cells = {(q.era, q.legacy_vocab) for q in queries}
        assert {("pre_2021", True), ("post_2021", False), ("post_2021", True)} <= cells

    def test_the_legacy_flag_matches_the_words_used(self, queries: list[Query]) -> None:
        """Pre-2021 party words: landlord, tenant, tenancy. ("tenancy" alone is not in
        latch.legal.eras, so expansion does not bridge it; the flag still records it.)"""
        for q in queries:
            says_legacy = any(w in q.query.lower() for w in ("landlord", "tenant", "tenancy"))
            assert q.legacy_vocab == says_legacy, q.id


class TestMetrics:
    def q(self, relevant: set[str]) -> Query:
        return Query("x", "text", date(2024, 1, 1), "post_2021", False, frozenset(relevant))

    def test_first_relevant_is_one_based(self) -> None:
        assert first_relevant(["31", "44"], frozenset({"44"})) == 2
        assert first_relevant(["31"], frozenset({"44"})) is None

    def test_recall_and_mrr(self) -> None:
        s = Scores()
        s.add(Outcome(self.q({"44"}), ("44", "31"), 0))  # rank 1
        s.add(Outcome(self.q({"44"}), ("31", "70", "1", "2", "44"), 0))  # rank 5
        s.add(Outcome(self.q({"44"}), ("31",), 0))  # miss
        row = s.row()
        assert row["recall@1"] == pytest.approx(1 / 3)
        assert row["recall@5"] == pytest.approx(2 / 3)
        assert row["recall@8"] == pytest.approx(2 / 3)
        assert row["mrr"] == pytest.approx((1 + 1 / 5) / 3)

    def test_wrong_era_rate_counts_returned_sections(self) -> None:
        s = Scores()
        s.add(Outcome(self.q({"44"}), ("44", "44"), 1))
        assert s.row()["wrong_era@8"] == pytest.approx(0.5)

    def test_breakdown_slices_by_era_and_vocabulary(self) -> None:
        legacy = Query("a", "landlord", date(2015, 1, 1), "pre_2021", True, frozenset({"31"}))
        modern = Query("b", "renter", date(2024, 1, 1), "post_2021", False, frozenset({"31"}))
        table = run_eval.breakdown([Outcome(legacy, ("31",), 0), Outcome(modern, ("44",), 0)])
        assert table["all"]["recall@1"] == pytest.approx(0.5)
        assert table["pre_2021"]["recall@1"] == 1.0 and table["post_2021"]["recall@1"] == 0.0
        assert table["legacy words"]["recall@1"] == 1.0

    def test_every_ablation_from_the_plan_is_run(self) -> None:
        assert set(run_eval.CONFIGS) == {
            "lexical (BM25)",
            "lexical (FTS)",
            "dense",
            "hybrid",
            "hybrid - expansion",
            "hybrid - temporal",
        }
