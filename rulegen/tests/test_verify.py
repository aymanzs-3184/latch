"""RG6 — the verification stack. Each test is the wrong answer the check exists to catch.

`tests.md` says an architecture test that has never failed has not been proven to test anything.
These tests are the "has failed once" evidence for V2-V5 and V8: each one feeds the check a
plausible wrong answer and asserts it is caught.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from rulegen.corpus import Corpus
from rulegen.intervals import Boundary, Interval
from rulegen.record_session import check_phrases, quote_for
from rulegen.schema import ParamValue, Quote, RouteResult, RuleExtraction
from rulegen.tests.conftest import ACT, REG_NEW, FakeCorpus
from rulegen.verify import (
    PACK_LEVEL,
    REQUIRED_FOR_VERIFIED,
    CheckResult,
    CheckSet,
    Outcome,
    consensus,
    dates,
    grounding,
    repro,
    values,
)

ROOT = Path(__file__).resolve().parents[2]


def extraction(
    value: str | None = "900.00",
    *,
    quote_text: str | None = (
        "For the purposes of section 31(3) of the Act, the prescribed amount is $900."
    ),
    act_id: str = REG_NEW,
    section_id: str = "17",
    version_label: str = "001",
    structural: bool = False,
) -> RuleExtraction:
    quote = (
        Quote(act_id=act_id, section_id=section_id, version_label=version_label, text=quote_text)
        if quote_text is not None
        else None
    )
    return RuleExtraction(
        rule_id="vic.bond.maximum",
        interval_id="vic.bond.maximum@2021-03-29",
        params=[ParamValue(name="rent_threshold", value=value, unit="AUD_per_week", quote=quote)],
        rule_applies=True,
        structural_change=structural,
    )


# ---- V2: the quote is really in the Act ------------------------------------------------


class TestV2Grounding:
    def test_a_real_quote_passes(self, corpus: FakeCorpus) -> None:
        [result] = grounding.check(extraction(), corpus)
        assert result.outcome == "passed"

    def test_an_invented_quote_fails(self, corpus: FakeCorpus) -> None:
        """The most dangerous error: a number with a quote that was never written."""
        [result] = grounding.check(extraction(quote_text="the prescribed amount is $1,200"), corpus)
        assert result.outcome == "failed"
        assert "not found" in result.detail

    def test_a_paraphrase_fails(self, corpus: FakeCorpus) -> None:
        [result] = grounding.check(
            extraction(quote_text="the prescribed amount for section 31(3) is $900"), corpus
        )
        assert result.outcome == "failed"

    def test_a_quote_attributed_to_the_wrong_section_fails(self, corpus: FakeCorpus) -> None:
        [result] = grounding.check(extraction(section_id="78"), corpus)
        assert result.outcome == "failed"

    def test_a_quote_attributed_to_a_version_that_has_no_such_section_fails(
        self, corpus: FakeCorpus
    ) -> None:
        [result] = grounding.check(extraction(act_id=ACT, section_id="999"), corpus)
        assert result.outcome == "failed"
        assert "not in the corpus" in result.detail

    def test_a_value_with_no_quote_fails(self, corpus: FakeCorpus) -> None:
        [result] = grounding.check(extraction(quote_text=None), corpus)
        assert result.outcome == "failed"
        assert "no quote" in result.detail

    def test_a_null_value_is_not_applicable_rather_than_passed(self, corpus: FakeCorpus) -> None:
        """Nothing was claimed, so nothing is grounded. Calling it `passed` would let a value
        the Act never states satisfy a gate."""
        [result] = grounding.check(extraction(value=None, quote_text=None), corpus)
        assert result.outcome == "not_applicable"

    def test_whitespace_differences_are_tolerated_because_the_corpus_normalises_them(
        self, corpus: FakeCorpus
    ) -> None:
        [result] = grounding.check(
            extraction(
                quote_text="For the purposes of section 31(3) of the Act,  the prescribed "
                "amount is $900."
            ),
            corpus,
        )
        assert result.outcome == "passed"


# ---- V3: the value is in the quote -----------------------------------------------------


class TestV3Values:
    def test_the_stated_number_passes(self) -> None:
        [result] = values.check(extraction())
        assert result.outcome == "passed"

    def test_a_right_quote_with_the_wrong_number_fails(self) -> None:
        """V2 passes here — the quote is genuine. Only V3 catches it."""
        [result] = values.check(extraction(value="760.00"))
        assert result.outcome == "failed"
        assert "not in the quote" in result.detail

    def test_a_trailing_decimal_is_the_same_quantity(self) -> None:
        """The Act prints "$900"; the schema requires "900.00"."""
        [result] = values.check(extraction(value="900.00"))
        assert result.outcome == "passed"

    def test_a_number_written_as_a_word_is_found(self) -> None:
        """The Act says "one month" and "ten business days" as often as it prints digits."""
        assert values.numbers_in("at least sixty days notice") >= {60}
        assert values.numbers_in("rent payable for one month") >= {1}
        assert values.numbers_in("within ten business days") >= {10}

    def test_thousands_separators_are_read(self) -> None:
        assert values.numbers_in("a bond exceeding $1,200") >= {1200}

    def test_a_word_inside_another_word_is_not_a_number(self) -> None:
        """ "one" inside "money" would make V3 pass on any value of 1."""
        assert 1 not in values.numbers_in("the money is held on trust")

    def test_a_null_value_is_not_applicable(self) -> None:
        [result] = values.check(extraction(value=None, quote_text=None))
        assert result.outcome == "not_applicable"


# ---- V4 and V5: independence -----------------------------------------------------------


def route_result(
    samples: list[RuleExtraction], *, model: str, agreement: dict[str, int]
) -> RouteResult:
    return RouteResult(
        route="a",
        rule_id="vic.bond.maximum",
        interval_id="vic.bond.maximum@2021-03-29",
        model=model,
        prompt_version="route_a_v1",
        samples=samples,
        consensus=samples[0] if samples else None,
        agreement=agreement,
    )


class TestV4SelfConsistency:
    def test_three_agreeing_samples_pass(self) -> None:
        result = route_result(
            [extraction()] * 3, model="claude-opus-5-5", agreement={"rent_threshold": 3}
        )
        [check] = consensus.check_self_consistency(result)
        assert check.outcome == "passed"

    def test_a_dissenting_sample_fails(self) -> None:
        result = route_result(
            [extraction(), extraction(), extraction("760.00")],
            model="claude-opus-5-5",
            agreement={"rent_threshold": 2},
        )
        [check] = consensus.check_self_consistency(result)
        assert check.outcome == "failed"
        assert "2/3" in check.detail

    def test_one_sample_is_inconclusive_never_passed(self) -> None:
        """A single deterministic reading cannot disagree with itself. Reporting 1/1 as `passed`
        would be a check that cannot fail — exactly what V14 exists to find."""
        result = route_result(
            [extraction()],
            model="claude-code-session:claude-opus-5",
            agreement={"rent_threshold": 1},
        )
        checks = consensus.check_self_consistency(result)
        assert all(c.outcome == "inconclusive" for c in checks)
        assert any("--mode api" in c.detail for c in checks)


class TestV5CrossModel:
    def test_no_route_b_is_inconclusive_with_a_reason(self) -> None:
        [check] = consensus.check_cross_model(extraction(), None)
        assert check.outcome == "inconclusive"
        assert "GEMINI_API_KEY" in check.detail

    def test_agreement_between_two_routes_passes(self) -> None:
        [check] = consensus.check_cross_model(extraction(), extraction(), route_b_model="gemini-x")
        assert check.outcome == "passed"

    def test_disagreement_fails_and_names_both_readings(self) -> None:
        [check] = consensus.check_cross_model(extraction("900.00"), extraction("760.00"))
        assert check.outcome == "failed"
        assert "'900.00'" in check.detail and "'760.00'" in check.detail

    def test_route_b_finding_no_grounded_value_fails_and_says_why(self) -> None:
        """Equality still fails, but the message must not read as a disagreement about the
        number: the reviewer is shown route B's own reason."""
        b = extraction(None, quote_text=None).model_copy(
            update={"notes": "rent_threshold: span did not align exactly; value discarded"}
        )
        [check] = consensus.check_cross_model(extraction("350.00"), b)
        assert check.outcome == "failed"
        assert "no grounded value" in check.detail
        assert "span did not align exactly" in check.detail


# ---- V8: the dates are real ------------------------------------------------------------


def interval(start: str, end: str | None, *, boundary_label: str | None = "002") -> Interval:
    return Interval(
        rule_id="vic.bond.maximum",
        interval_id=f"vic.bond.maximum@{start}",
        start=date.fromisoformat(start),
        end=date.fromisoformat(end) if end else None,
        targets=(),
        boundary=(
            Boundary(act_id=ACT, version_no=int(boundary_label), version_label=boundary_label)
            if boundary_label
            else None
        ),
        dates=(date.fromisoformat(start),),
        renumbered={},
        missing_seeds=(),
        unexpected_candidates=(),
    )


class TestV8Dates:
    def test_real_commencement_dates_pass(self, corpus: FakeCorpus) -> None:
        results = dates.check_interval(interval("2021-03-29", None), corpus)
        assert all(r.outcome == "passed" for r in results), [r.detail for r in results]

    def test_a_typod_start_fails(self, corpus: FakeCorpus) -> None:
        """`tests.md`: a typo'd commencement date is the most dangerous legal bug, because every
        test written against the typo passes."""
        results = dates.check_interval(interval("2021-03-28", None), corpus)
        assert any(r.outcome == "failed" and "start" in r.detail for r in results)

    def test_a_typod_end_fails(self, corpus: FakeCorpus) -> None:
        results = dates.check_interval(interval("2011-01-01", "2021-03-30"), corpus)
        assert any(r.outcome == "failed" and "end" in r.detail for r in results)

    def test_a_boundary_that_commenced_on_another_day_fails(self, corpus: FakeCorpus) -> None:
        results = dates.check_interval(interval("2021-03-29", None, boundary_label="001"), corpus)
        assert any(r.outcome == "failed" and "boundary" in r.detail for r in results)

    def test_an_open_interval_has_no_end_to_check(self, corpus: FakeCorpus) -> None:
        results = dates.check_interval(interval("2021-03-29", None), corpus)
        assert any("open interval" in r.detail for r in results)


class TestV8Revocations:
    def test_a_revocation_claim_checked_against_the_revoking_text_passes(
        self, corpus: FakeCorpus, tmp_path: Path
    ) -> None:
        sources = tmp_path / "sources.yaml"
        sources.write_text(
            "sources:\n"
            "  - instrument_id: reg2008\n"
            "    kind: regulation\n"
            "    tier: 1\n"
            "    title: Residential Tenancies Regulations 2008\n"
            "    index_url: https://example.invalid\n"
            "    revoked_by: reg2021\n",
            encoding="utf-8",
        )
        [result] = dates.check_revocations(corpus, sources)
        assert result.outcome == "passed"
        assert "reg2021 s4 revokes" in result.detail

    def test_a_wrong_revocation_claim_fails(self, corpus: FakeCorpus, tmp_path: Path) -> None:
        """A wrong `revoked_by` silently takes a whole set of Regulations out of force and
        changes which threshold applies."""
        sources = tmp_path / "sources.yaml"
        sources.write_text(
            "sources:\n"
            "  - instrument_id: reg2008\n"
            "    kind: regulation\n"
            "    tier: 1\n"
            "    title: Rooming House Standards Regulations 2012\n"
            "    index_url: https://example.invalid\n"
            "    revoked_by: reg2021\n",
            encoding="utf-8",
        )
        [result] = dates.check_revocations(corpus, sources)
        assert result.outcome == "failed"

    @pytest.mark.slow
    def test_the_real_revocation_chain_holds(self, real_corpus: Corpus) -> None:
        results = dates.check_revocations(real_corpus, ROOT / "rulegen" / "sources.yaml")
        assert results
        assert not [r for r in results if r.outcome == "failed"], [r.detail for r in results]


# ---- V13: reproducibility --------------------------------------------------------------


class TestV13Reproducibility:
    def test_identical_fingerprints_pass(self) -> None:
        [result] = repro.check({"a.yaml": "x"}, {"a.yaml": "x"})
        assert result.outcome == "passed"

    def test_a_changed_file_fails(self) -> None:
        [result] = repro.check({"a.yaml": "x"}, {"a.yaml": "y"})
        assert result.outcome == "failed" and "changed" in result.detail

    def test_a_new_or_removed_file_fails(self) -> None:
        assert repro.check({}, {"a.yaml": "x"})[0].outcome == "failed"
        assert repro.check({"a.yaml": "x"}, {})[0].outcome == "failed"

    def test_line_endings_do_not_count_as_a_change(self, tmp_path: Path) -> None:
        """A Windows checkout must not fail V13 for a reason that has nothing to do with the law."""
        (tmp_path / "a.yaml").write_bytes(b"id: x\r\nversion: 1\r\n")
        crlf = repro.fingerprint(tmp_path)
        (tmp_path / "a.yaml").write_bytes(b"id: x\nversion: 1\n")
        assert repro.fingerprint(tmp_path) == crlf


# ---- the status ladder -----------------------------------------------------------------


class TestCheckSet:
    def test_a_value_is_verified_only_when_every_required_check_passed(self) -> None:
        checks = CheckSet()
        for name in REQUIRED_FOR_VERIFIED:
            checks.add(CheckResult(name, name, "passed", param="x"))
        assert checks.verified("x")
        assert checks.blocking("x") == []

    def test_an_absent_check_is_not_a_pass(self) -> None:
        """Forgetting to run a check must not quietly enable a rule."""
        checks = CheckSet()
        checks.add(CheckResult("V2", "n", "passed", param="x"))
        assert not checks.verified("x")
        assert "V3:not run" in checks.blocking("x")

    def test_inconclusive_is_not_a_pass(self) -> None:
        checks = CheckSet()
        for name in REQUIRED_FOR_VERIFIED:
            outcome: Outcome = "inconclusive" if name == "V4" else "passed"
            checks.add(CheckResult(name, name, outcome, param="x"))
        assert not checks.verified("x")
        assert checks.blocking("x") == ["V4:inconclusive"]

    def test_the_grid_reports_the_worst_outcome_per_check(self) -> None:
        checks = CheckSet()
        checks.add(CheckResult("V2", "n", "passed", param="a"))
        checks.add(CheckResult("V2", "n", "failed", param="b"))
        assert checks.grid()["V2"] == "failed"

    def test_pack_level_failures_are_separated_from_value_failures(self) -> None:
        checks = CheckSet()
        checks.add(CheckResult("V2", "n", "failed", param="a"))
        checks.add(CheckResult("V1", "n", "failed"))
        assert [r.check for r in checks.pack_level_failures()] == ["V1"]
        # V7 too: §4 says a second text copy disagreeing with our parse "build fails".
        assert {"V1", "V7", "V8", "V11", "V12", "V13", "V14"} == set(PACK_LEVEL)


# ---- the session recorder's own grounding ----------------------------------------------


class TestQuoteFor:
    def test_it_copies_the_sentence_containing_the_phrase(self, corpus: FakeCorpus) -> None:
        sections = list(corpus.sections(REG_NEW, "001").values())
        quote = quote_for("the prescribed amount is $900", sections, REG_NEW)
        assert quote is not None
        assert quote.text == (
            "For the purposes of section 31(3) of the Act, the prescribed amount is $900."
        )

    def test_it_returns_none_when_the_phrase_is_absent(self, corpus: FakeCorpus) -> None:
        sections = list(corpus.sections(REG_NEW, "001").values())
        assert quote_for("at least 90 days notice", sections, None) is None

    def test_it_can_be_pinned_to_one_instrument(self, corpus: FakeCorpus) -> None:
        """Both the Act's $350 and the Regulations' $900 are thresholds; a reading has to be able
        to say which instrument it is reading from."""
        sections = [
            *corpus.sections(ACT, "001").values(),
            *corpus.sections(REG_NEW, "001").values(),
        ]
        quote = quote_for("$350", sections, ACT)
        assert quote is not None and quote.act_id == ACT

    def test_every_quote_it_produces_is_verbatim(self, corpus: FakeCorpus) -> None:
        """The recorder's whole claim: the value is a judgement, the evidence is copied."""
        sections = list(corpus.sections(REG_NEW, "001").values())
        quote = quote_for("prescribed amount is $900", sections, None)
        assert quote is not None
        [result] = grounding.check(
            extraction(quote_text=quote.text, act_id=quote.act_id, section_id=quote.section_id),
            corpus,
        )
        assert result.outcome == "passed"

    @pytest.mark.slow
    def test_every_recorded_phrase_still_appears_in_the_real_corpus(
        self, real_corpus: Corpus
    ) -> None:
        """A phrase that stops matching means a reading describes text that no longer exists."""
        assert check_phrases(real_corpus) == []
