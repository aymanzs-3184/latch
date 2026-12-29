"""RT1/RT2 unit tests: the pure parts of retrieval — no database, no model."""

from __future__ import annotations

from datetime import date

import pytest

from latch.retrieval import chunk, dense, expand, fuse, index, lexical, search
from latch.retrieval.chunk import Chunk

D1, D2 = date(2011, 1, 1), date(2021, 3, 29)


def make_chunk(section_id: str = "44", ix: int = 0, body: str = "text", **kw: object) -> Chunk:
    fields: dict[str, object] = {
        "act_id": "rta1997vic",
        "section_id": section_id,
        "text_sha": "sha",
        "valid_from": D1,
        "valid_to": D2,
        "chunk_ix": ix,
        "heading": f"s {section_id} Heading",
        "body": body,
    }
    fields.update(kw)
    return Chunk(**fields)  # type: ignore[arg-type]  # test-only kwargs


class TestChunking:
    def test_a_short_section_is_one_chunk_with_the_section_number_in_its_heading(self) -> None:
        [only] = chunk.chunk_section(
            act_id="rta1997vic",
            section_id="31",
            heading="What is the maximum bond?",
            body="(1) A residential rental provider must not demand a bond above one month.",
            text_sha="abc",
            valid_from=D2,
            valid_to=None,
        )
        assert only.heading == "s 31 What is the maximum bond?"
        assert only.chunk_ix == 0 and only.valid_from == D2 and only.valid_to is None
        assert only.text.startswith("s 31 What is the maximum bond?\n(1)")

    def test_a_long_section_splits_on_subsections_and_every_chunk_keeps_the_heading(
        self,
    ) -> None:
        body = "\n".join(f"({i}) " + " ".join(["word"] * 60) for i in range(1, 6))
        chunks = chunk.chunk_section(
            act_id="rta1997vic",
            section_id="44",
            heading="Rent increases",
            body=body,
            text_sha="abc",
            valid_from=D1,
            valid_to=D2,
            max_tokens=200,
        )
        assert len(chunks) > 1
        assert [c.chunk_ix for c in chunks] == list(range(len(chunks)))
        assert all(c.heading == "s 44 Rent increases" for c in chunks)
        assert all(c.body.startswith("(") for c in chunks)  # cut only at a subsection
        assert all(chunk.approx_tokens(c.text) <= 200 for c in chunks)
        assert "\n".join(c.body for c in chunks) == body  # nothing lost or duplicated

    def test_one_oversized_subsection_is_never_cut(self) -> None:
        body = "(1) " + "word " * 400
        chunks = chunk.chunk_section(
            act_id="a",
            section_id="1",
            heading="h",
            body=body,
            text_sha="s",
            valid_from=D1,
            valid_to=None,
            max_tokens=100,
        )
        assert len(chunks) == 1 and chunks[0].body == body.strip()

    def test_the_lead_in_stays_with_the_first_subsection(self) -> None:
        assert chunk.split_subsections(
            "Lead in\n(1) First.\n(2) Second\n(a) para\n(4A) Third."
        ) == [
            "Lead in\n(1) First.",
            "(2) Second\n(a) para",  # a paragraph label (a) is not a subsection
            "(4A) Third.",
        ]

    def test_chunks_are_versioned_like_their_intervals(self) -> None:
        rows = [
            ("rta1997vic", "44", "Rent increases", "(1) 60 days.", "s1", D1, D2),
            ("rta1997vic", "44", "Rent increases", "(1) 90 days.", "s2", D2, None),
        ]
        a, b = chunk.chunk_all(rows)
        assert (a.valid_from, a.valid_to, b.valid_from, b.valid_to) == (D1, D2, D2, None)
        assert a.content_sha != b.content_sha


class TestExpansion:
    def test_modern_and_legacy_party_terms_are_added(self) -> None:
        assert expand.expand("can my landlord keep the bond").endswith("rental provider")
        assert "tenant" in expand.expand("how much notice must the renter get")

    def test_a_query_without_party_terms_is_unchanged(self) -> None:
        assert expand.expand("bond limit") == "bond limit"


class TestFusion:
    def test_reciprocal_rank_fusion_score(self) -> None:
        fused = dict(fuse.rrf([["a", "b"], ["b", "c"]], k=60))
        assert fused["b"] == pytest.approx(1 / 62 + 1 / 61)
        assert fused["a"] == pytest.approx(1 / 61)

    def test_an_item_in_both_rankings_beats_one_in_a_single_ranking(self) -> None:
        best, _score = fuse.rrf([["a", "b"], ["b", "c"]])[0]
        assert best == "b"

    def test_ties_are_broken_deterministically(self) -> None:
        one = fuse.rrf([["x"], ["y"]])
        two = fuse.rrf([["y"], ["x"]])
        assert one == two

    def test_a_repeat_within_one_ranking_counts_once(self) -> None:
        assert dict(fuse.rrf([["a", "a"]]))["a"] == pytest.approx(1 / 61)


class TestLexical:
    def test_tokenize_drops_stopwords_and_punctuation_but_keeps_legal_words(self) -> None:
        assert lexical.tokenize("Can the landlord NOT give notice within 60 days?") == [
            "landlord",
            "not",
            "give",
            "notice",
            "within",
            "60",
            "days",
        ]

    @pytest.mark.parametrize(
        ("query", "refs"),
        [
            ("what does s 44 say", ["44"]),
            ("section 91ZZA and s. 31", ["91ZZA", "31"]),
            ("bond limit", []),
        ],
    )
    def test_section_refs(self, query: str, refs: list[str]) -> None:
        assert lexical.section_refs(query) == refs

    def test_bm25_ranks_the_matching_chunk_first_and_drops_non_matches(self) -> None:
        docs = [
            (1, "31", "s 31 What is the maximum bond? one month's rent"),
            (2, "44", "s 44 Rent increases notice of a proposed rent increase 90 days"),
            (3, "70", "s 70 Pets a renter may keep a pet"),
        ]
        assert lexical.bm25_order("notice of rent increase", docs, limit=10)[0] == 2
        assert 3 not in lexical.bm25_order("notice of rent increase", docs, limit=10)

    def test_a_named_section_is_ranked_first(self) -> None:
        docs = [
            (1, "31", "s 31 What is the maximum bond? bond bond bond"),
            (2, "44", "s 44 Rent increases"),
        ]
        assert lexical.bm25_order("bond under s 44", docs, limit=10)[0] == 2

    def test_every_query_applies_the_same_temporal_filter(self) -> None:
        """The filter is spelled out in each query (no SQL is built from strings at runtime);
        this keeps the copies identical."""
        for sql in (lexical.BM25_CANDIDATES, lexical.FTS_RANKED, dense.NEAREST):
            assert lexical.IN_FORCE in sql

    def test_the_fts_query_cannot_carry_tsquery_syntax(self) -> None:
        assert lexical._or_query("bond & !rent | (days)") == "bond | rent | days"


class TestDense:
    def test_vector_literal(self) -> None:
        assert dense.vector_literal([0.5, -0.25, 1.0]) == "[0.5,-0.25,1]"


class TestIndexPlan:
    def test_unchanged_rows_are_kept_changed_replaced_and_gone_deleted(self) -> None:
        same = make_chunk("31")
        changed = make_chunk("44", body="new text")
        new = make_chunk("70")
        existing = {
            ("rta1997vic", "31", D1, 0): (same.content_sha, same.valid_to),
            ("rta1997vic", "44", D1, 0): ("old-sha", D2),
            ("rta1997vic", "99", D1, 0): ("gone", D2),
        }
        insert, delete = index.plan([same, changed, new], existing)
        assert {c.section_id for c in insert} == {"44", "70"}
        assert delete == [("rta1997vic", "44", D1, 0), ("rta1997vic", "99", D1, 0)]

    def test_a_closed_interval_is_rewritten(self) -> None:
        """A new Act version ends the current interval: same text, new valid_to."""
        now_closed = make_chunk("31", valid_to=date(2026, 9, 9))
        existing: dict[index.ChunkKey, tuple[str, date | None]] = {
            ("rta1997vic", "31", D1, 0): (now_closed.content_sha, None)
        }
        insert, delete = index.plan([now_closed], existing)
        assert insert == [now_closed] and delete == [("rta1997vic", "31", D1, 0)]


class TestCollapse:
    def test_a_section_ranks_at_its_best_chunk(self) -> None:
        owner = {1: ("a", "44", D1), 2: ("a", "31", D1), 3: ("a", "44", D1)}
        assert search.collapse([3, 2, 1], owner) == [("a", "44", D1), ("a", "31", D1)]
