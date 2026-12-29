"""Phase 5 (IMPLEMENTATION_PHASES P5.1): what unlocks vic.bond.maximum v1 and v2.

- a param read only where its provision is a source (`only_with`), so every other interval's
  request (and cassette key) is unchanged;
- route B alignment that tolerates what the legal normaliser ignores, never a different text;
- raw spans in route B cassettes, re-derived on replay;
- multi-model replay that records the model which actually answered, and refuses a pair of
  readers from one company per interval;
- the reg 9 golden cases.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest
import yaml

from latch.contracts import RuleId
from latch.rules.tests.factories import make_pack
from rulegen import compile as compile_mod
from rulegen import extract_a, extract_b
from rulegen.compile import run_value_checks
from rulegen.discover import ParamSpec, RuleTargetSpec, load_targets
from rulegen.extract_a import (
    Cassettes,
    ExtractionError,
    SessionClient,
    build_request,
    extract_interval,
)
from rulegen.extract_b import CassettesB, ReplayClientB, Span, build_request_b, reading_from_spans
from rulegen.pipeline import Pipeline
from rulegen.schema import ParamValue, Quote, RouteResult, RuleExtraction
from rulegen.tests.conftest import ACT, REG_NEW, FakeCorpus, build_corpus, section
from rulegen.tests.test_phase4 import interval
from rulegen.verify import golden

ROOT = Path(__file__).resolve().parents[2]
REG9 = "rtr2019vic/9"


@pytest.fixture
def reg9_spec(bond_spec: RuleTargetSpec) -> RuleTargetSpec:
    long = ParamSpec("long_lease_threshold", "AUD_per_week", only_with=(f"{REG_NEW}/17",))
    return dataclasses.replace(bond_spec, params=(*bond_spec.params, long))


# ---- only_with --------------------------------------------------------------------------


class TestParamsForAnInterval:
    def test_a_provision_bound_param_is_asked_only_where_the_provision_is(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec, reg9_spec: RuleTargetSpec
    ) -> None:
        with_reg = interval("2021-03-29", None, ((ACT, "31", "002"), (REG_NEW, "17", "001")))
        without = interval("2011-01-01", "2021-03-29", ((ACT, "31", "001"),))
        asked = [n for n, _u in build_request(reg9_spec, with_reg, corpus).params]
        assert asked == ["rent_threshold", "cap_months", "long_lease_threshold"]
        # Elsewhere the request is byte-identical to the rule without the param: same cassette.
        old = build_request(bond_spec, without, corpus)
        new = build_request(reg9_spec, without, corpus)
        assert new.params == old.params and new.prompt() == old.prompt()
        assert new.key(model="m", prompt_sha="p", sample_ix=0) == old.key(
            model="m", prompt_sha="p", sample_ix=0
        )
        old_b = build_request_b(bond_spec, without, corpus)
        new_b = build_request_b(reg9_spec, without, corpus)
        assert new_b.key(model="g") == old_b.key(model="g")

    def test_targets_yaml_ties_the_long_lease_threshold_to_reg_9(self) -> None:
        spec = load_targets(ROOT / "rulegen" / "targets.yaml")["vic.bond.maximum"]
        (long,) = [p for p in spec.params if p.name == "long_lease_threshold"]
        assert long.only_with == (REG9,)
        assert {p.name for p in spec.params_for(())} == {"rent_threshold", "cap_months"}


# ---- route B alignment ------------------------------------------------------------------


class TestNormalisedAlignment:
    def _req(self, corpus: FakeCorpus, bond_spec: RuleTargetSpec) -> extract_b.RequestB:
        iv = interval("2011-01-01", "2021-03-29", ((ACT, "31", "001"),))
        return build_request_b(bond_spec, iv, corpus)

    def test_spacing_and_a_typographic_dash_still_align_to_the_documents_own_text(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        req = self._req(corpus, bond_spec)
        # The model re-spaced the words and offered no offsets.
        span = Span(
            "rent_threshold", "rent  payable for 1 week   exceeds $350", "350.00", None, None
        )
        got = reading_from_spans(req, [span], model="g")
        p = got.extraction.param("rent_threshold")
        assert p is not None and p.value == "350.00" and p.quote is not None
        assert p.quote.text == "rent payable for 1 week exceeds $350"  # the document's chars
        (g,) = got.grounding
        assert g.status == "normalised"
        block = req.blocks()[0][2]
        assert block[g.start : g.end] == p.quote.text

    def test_a_span_that_drops_a_line_break_and_paragraph_number_aligns(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """The real 2011 reading: "exceeds-$350" for the Act's "exceeds-" / "(a) $350"."""
        extra = section(
            ACT, "001", "31A", "Threshold",
            "(3) It does not apply if the rent for 1 week exceeds-\n(a) $350; or\n(b) more.",
        )  # fmt: skip
        fake = build_corpus({(ACT, "001"): [extra]})
        iv = interval("2011-01-01", "2021-03-29", ((ACT, "31A", "001"),))
        req = build_request_b(bond_spec, iv, fake)
        span = Span("rent_threshold", "the rent for 1 week exceeds-$350", "350.00", None, None)
        got = reading_from_spans(req, [span], model="g")
        p = got.extraction.param("rent_threshold")
        assert p is not None and p.value == "350.00" and p.quote is not None
        assert p.quote.text == "the rent for 1 week exceeds-\n(a) $350"  # the Act's own text
        # A paragraph number is only skipped where it opens a line, never a word or a digit.
        wrong = Span("rent_threshold", "the rent for 1 week exceeds $3500", "3500.00", None, None)
        assert (
            reading_from_spans(req, [wrong], model="g").extraction.values["rent_threshold"] is None
        )

    def test_different_words_still_do_not_align(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        req = self._req(corpus, bond_spec)
        span = Span("rent_threshold", "rent payable for 1 week exceeds $360", "360.00", None, None)
        got = reading_from_spans(req, [span], model="g")
        assert got.extraction.values["rent_threshold"] is None
        assert "did not align" in got.extraction.notes

    def test_a_text_found_twice_is_ambiguous_and_discarded(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        iv = interval("2021-03-29", None, ((REG_NEW, "17", "001"), (REG_NEW, "78", "001")))
        req = build_request_b(bond_spec, iv, corpus)
        span = Span("rent_threshold", "the prescribed amount is  $900", "900.00", None, None)
        got = reading_from_spans(req, [span], model="g")
        assert got.extraction.values["rent_threshold"] is None

    def test_exact_offsets_still_win(self, corpus: FakeCorpus, bond_spec: RuleTargetSpec) -> None:
        req = self._req(corpus, bond_spec)
        doc = req.document()
        text = "exceeds $350"
        start = doc.index(text)
        got = reading_from_spans(
            req, [Span("rent_threshold", text, "350.00", start, start + len(text))], model="g"
        )
        assert [g.status for g in got.grounding] == ["exact"]


# ---- cassettes: raw spans, several models -------------------------------------------------


class TestRouteBCassettes:
    def test_raw_spans_are_kept_and_re_derived_on_replay(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        iv = interval("2011-01-01", "2021-03-29", ((ACT, "31", "001"),))
        req = build_request_b(bond_spec, iv, corpus)
        spans = [Span("rent_threshold", "exceeds  $350", "350.00", None, None)]
        # Recorded under an older, stricter alignment: the stored reading has no value...
        stale = reading_from_spans(req, [], model="google/gemma3:12b")
        cassettes = CassettesB(tmp_path)
        cassettes.write(req.key(model="google/gemma3:12b"), req, stale, spans)
        payload = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
        assert payload["spans"][0]["extraction_text"] == "exceeds  $350"
        # ...but replay re-reads the raw spans with today's alignment.
        got = ReplayClientB(cassettes, model="google/gemma3:12b").read(req)
        assert got.extraction.values["rent_threshold"] == "350.00"

    def test_replay_falls_back_through_the_listed_models(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        iv = interval("2011-01-01", "2021-03-29", ((ACT, "31", "001"),))
        req = build_request_b(bond_spec, iv, corpus)
        cassettes = CassettesB(tmp_path)
        reading = reading_from_spans(req, [], model="google/gemma3:12b")
        cassettes.write(req.key(model="google/gemma3:12b"), req, reading)
        client = ReplayClientB(
            cassettes, model="google/gemini-2.5-pro", fallbacks=("google/gemma3:12b",)
        )
        assert client.read(req).model == "google/gemma3:12b"

    def test_the_env_list_builds_a_multi_model_replay(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        for key in (
            "OPENROUTER_API_KEY",
            "GEMINI_API_KEY",
            "LANGEXTRACT_API_KEY",
            "OPENAI_API_KEY",
        ):
            monkeypatch.delenv(key, raising=False)
        monkeypatch.delenv(extract_b.ROUTE_B_BASE_URL_ENV, raising=False)
        monkeypatch.setenv(
            "LATCH_RULEGEN_ROUTE_B_MODEL", "google/gemini-2.5-pro, google/gemma3:12b"
        )
        client = extract_b.build_client_b(CassettesB(tmp_path), mode="replay")
        assert isinstance(client, ReplayClientB)
        assert client.models == ("google/gemini-2.5-pro", "google/gemma3:12b")


def _extraction(iid: str, value: str, quote: Quote) -> RuleExtraction:
    return RuleExtraction(
        rule_id="vic.bond.maximum",
        interval_id=iid,
        params=[
            ParamValue(name="rent_threshold", value=value, unit="AUD_per_week", quote=quote),
            ParamValue(name="cap_months", value="1", unit="months", quote=quote),
        ],
        rule_applies=True,
        structural_change=False,
    )


class TestRouteAMultiModelReplay:
    def test_each_request_is_answered_by_one_model_and_says_which(
        self,
        tmp_path: Path,
        corpus: FakeCorpus,
        bond_spec: RuleTargetSpec,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        iv = interval("2011-01-01", "2021-03-29", ((ACT, "31", "001"),))
        req = build_request(bond_spec, iv, corpus)
        cassettes = Cassettes(tmp_path)
        quote = Quote(act_id=ACT, section_id="31", version_label="001", text="exceeds $350")
        recorder = SessionClient(cassettes, model="qwen2.5:7b")
        for i in range(3):
            recorder.record(req, i, _extraction(iv.interval_id, "350.00", quote))
        monkeypatch.setenv(extract_a.REPLAY_MODEL_ENV, "gpt-5.5-2026-04-23, qwen2.5:7b")
        client = extract_a.build_client(cassettes, mode="session")
        assert extract_a.models_of(client) == ("gpt-5.5-2026-04-23", "qwen2.5:7b")
        result = extract_interval(bond_spec, iv, corpus, client, samples=3)
        assert result.model == "qwen2.5:7b"
        assert result.agreement == {"rent_threshold": 3, "cap_months": 3}

    def test_a_missing_reading_names_every_model_tried(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        iv = interval("2011-01-01", "2021-03-29", ((ACT, "31", "001"),))
        client = SessionClient(Cassettes(tmp_path), model="a", fallbacks=("b",))
        with pytest.raises(extract_a.MissingCassette, match="also tried b"):
            client.sample(build_request(bond_spec, iv, corpus), 0)


class TestIndependencePerInterval:
    def test_route_b_from_route_as_company_is_not_a_second_opinion(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        iv = interval("2011-01-01", "2021-03-29", ((ACT, "31", "001"),))
        quote = Quote(act_id=ACT, section_id="31", version_label="001", text="exceeds $350")
        extraction = _extraction(iv.interval_id, "350.00", quote)

        def result(route: str, model: str) -> RouteResult:
            return RouteResult(
                route=route, rule_id=bond_spec.rule_id, interval_id=iv.interval_id, model=model,
                prompt_version="p", samples=[extraction], consensus=extraction,
                agreement={"rent_threshold": 1, "cap_months": 1},
            )  # fmt: skip

        checks = run_value_checks(
            bond_spec, iv, result("a", "qwen2.5:7b"), corpus, route_b=result("b", "qwen/qwen3:4b")
        )
        v5 = [r for r in checks.results if r.check == "V5"]
        assert v5 and all(r.outcome != "passed" for r in v5)
        assert any("same company" in r.detail for r in v5)


# ---- reg 9 golden cases ---------------------------------------------------------------


def _reg9_rule() -> dict[str, object]:
    return {
        "id": "vic.bond.maximum",
        "version": 1,
        "effective_from": "2019-04-03",
        "effective_to": "2021-03-29",
        "act_version": 85,
        "temporal_anchor": "agreement_date",
        "inputs": {
            "required": ["bond_amount"],
            "derived": ["weekly_rent", "fixed_term_over_5_years"],
        },
        "constants": {
            "rent_threshold": {"value": "350.00", "status": "PENDING_LEGAL_REVIEW"},
            "cap_months": {"value": "1", "status": "PENDING_LEGAL_REVIEW"},
            "long_lease_threshold": {"value": "760.00", "status": "PENDING_LEGAL_REVIEW"},
        },
        "not_applicable_when": (
            "weekly_rent > (long_lease_threshold if fixed_term_over_5_years else rent_threshold)"
        ),
        "undetermined_when": "fixed_term_over_5_years and weekly_rent > rent_threshold",
        "compute": {"cap": "round(weekly_rent * 52 / 12 * cap_months, 2)"},
        "compute_note": "CAV method",
        "tolerance": "10.00",
        "breach_when": "bond_amount > cap + tolerance",
        "severity": "high",
        "params": ["bond_amount", "cap"],
        "citation": {"section_id": "31", "status": "PENDING_LEGAL_REVIEW"},
    }


class TestReg9GoldenCases:
    def test_the_generated_cases_pass_and_cover_both_thresholds(self, tmp_path: Path) -> None:
        pack = make_pack(tmp_path, _reg9_rule())
        cases = golden.generate(pack, "vic.bond.maximum")
        names = {c.name for c in cases}
        assert {
            "v1_long_lease_rent_one_cent_above_threshold_undetermined",
            "v1_long_lease_rent_above_long_threshold_not_applicable",
            "v1_term_of_exactly_5_years_keeps_the_threshold",
        } <= names
        assert all("start_date" in c.facts for c in cases if "_bond_" in c.name)
        [verdict] = golden.check(pack, {"vic.bond.maximum": cases})
        assert verdict.outcome == "passed", verdict.detail

    def test_a_mutated_long_lease_threshold_fails_them(self, tmp_path: Path) -> None:
        (tmp_path / "good").mkdir()
        (tmp_path / "bad").mkdir()
        good = make_pack(tmp_path / "good", _reg9_rule())
        cases = golden.generate(good, "vic.bond.maximum")
        rule = _reg9_rule()
        constants = dict(rule["constants"])  # type: ignore[call-overload]  # a plain dict above
        constants["long_lease_threshold"] = {"value": "761.00", "status": "PENDING_LEGAL_REVIEW"}
        rule["constants"] = constants
        bad = make_pack(tmp_path / "bad", rule)
        [verdict] = golden.check(bad, {"vic.bond.maximum": cases})
        assert verdict.outcome == "failed"
        assert "long_threshold" in verdict.detail

    @pytest.mark.parametrize("long_lease", [False, True])
    def test_the_committed_template_renders_a_rule_the_loader_accepts(
        self, tmp_path: Path, long_lease: bool
    ) -> None:
        constants = {
            "rent_threshold": {"value": "350.00", "status": "PENDING_LEGAL_REVIEW", "source": None},
            "cap_months": {"value": "1", "status": "PENDING_LEGAL_REVIEW", "source": None},
        }
        if long_lease:
            constants["long_lease_threshold"] = {
                "value": "760.00",
                "status": "PENDING_LEGAL_REVIEW",
                "source": None,
            }
        body = compile_mod.environment().get_template("vic.bond.maximum.yaml.j2").render(
            id="vic.bond.maximum", version=1, effective_from="2019-04-03",
            effective_to="2021-03-29", act_version=85, boundary=None, boundary_note="-",
            constants=constants,
            citation={"act_id": ACT, "section_id": "31", "status": "PENDING_LEGAL_REVIEW"},
            tolerance="10.00", weeks_divisor=12, generated_by="test", evidence="e.json",
            evidence_sha256="0" * 64, enabled=False, certified_by="null", certified_on="null",
            shape_note="-", resolved_by="", resolution_lines=[],
        )  # fmt: skip
        rule = yaml.safe_load(body)
        assert ("undetermined_when" in rule) is long_lease
        assert ("fixed_term_over_5_years" in rule["inputs"]["derived"]) is long_lease
        pack = make_pack(tmp_path, rule)  # the loader compiles every expression
        compiled = pack.rules[RuleId("vic.bond.maximum")][0]
        assert (compiled.undetermined is not None) is long_lease


# ---- 2026-10-19: what enabled v2 (reg 9 read by route B, V10 judged, s 31(2)(c) settled) ----


class TestRouteBParamNotes:
    def test_a_noted_param_is_described_only_where_it_is_asked(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec, reg9_spec: RuleTargetSpec
    ) -> None:
        with_reg = interval("2021-03-29", None, ((ACT, "31", "002"), (REG_NEW, "17", "001")))
        without = interval("2011-01-01", "2021-03-29", ((ACT, "31", "001"),))
        asked = build_request_b(reg9_spec, with_reg, corpus)
        assert asked.notes == (
            ("long_lease_threshold", extract_b.PARAM_NOTES_B["long_lease_threshold"]),
        )
        assert "long_lease_threshold is the weekly-rent figure" in asked.prompt()
        # The note is part of the key: a reading made without it is not served for it.
        assert asked.key(model="g") != dataclasses.replace(asked, notes=()).key(model="g")
        # Where the param is not asked, nothing changes (the committed cassettes still replay).
        assert build_request_b(reg9_spec, without, corpus).notes == ()
        assert (
            build_request_b(reg9_spec, without, corpus).prompt()
            == build_request_b(bond_spec, without, corpus).prompt()
        )


class TestV5ComparesNumbers:
    @staticmethod
    def _cap(value: str | None) -> RuleExtraction:
        quote = Quote(act_id=ACT, section_id="31", version_label="002", text="for one month")
        return RuleExtraction(
            rule_id="vic.bond.maximum",
            interval_id="vic.bond.maximum@2019-04-03",
            params=[ParamValue(name="cap_months", value=value, unit="months", quote=quote)],
            rule_applies=True,
            structural_change=False,
        )

    def test_one_number_written_two_ways_agrees(self) -> None:
        from rulegen.verify import consensus  # noqa: PLC0415

        [check] = consensus.check_cross_model(self._cap("1"), self._cap("1.00"), route_b_model="g")
        assert check.outcome == "passed"
        assert "route B wrote 1.00" in check.detail

    def test_a_different_number_still_fails(self) -> None:
        from rulegen.verify import consensus  # noqa: PLC0415

        [check] = consensus.check_cross_model(self._cap("1"), self._cap("1.01"))
        assert check.outcome == "failed"


class TestReg9Premise:
    def test_a_regulation_filling_one_paragraph_names_the_act_subsection(self) -> None:
        from rulegen.verify import entailment  # noqa: PLC0415

        ref = entailment._ACT_SUBSECTION_REF.search(
            "For the purposes of section 31(3)(b) of the Act, the prescribed amount for a "
            "tenancy agreement ... prescribed for the purposes of section 26(1A)(b)(ii) of the Act"
        )
        assert ref is not None and ref.groups() == ("31", "3")
        assert entailment.claim(
            ParamValue(name="long_lease_threshold", value="760.00", unit="AUD_per_week")
        ) == (
            "The amount prescribed for a standard form tenancy agreement for a fixed term of more "
            "than 5 years is $760 a week."
        )


class TestS31TwoCIsSettled:
    def test_the_third_condition_of_the_residence_exception_is_covered_on_its_own(self) -> None:
        spec = load_targets(ROOT / "rulegen" / "targets.yaml")["vic.bond.maximum"]
        alone = Quote(
            act_id="rta1997vic",
            section_id="31",
            version_label="085",
            text=(
                "(c) that states that the landlord intends to resume occupancy of the premises on "
                "the termination of the tenancy agreement."
            ),
        )
        assert spec.resolutions.uncovered([alone]) == []
        [match] = spec.resolutions.matched([alone])
        assert match["treatment"] == "exception_outside_lease"


class TestRouteBCanonicalNumbers:
    @pytest.mark.parametrize(
        ("value", "unit", "canonical"),
        [
            ("1.00", "months", "1"),
            ("10", "business_days", "10"),
            ("350", "AUD_per_week", "350.00"),
            ("760.00", "AUD_per_week", "760.00"),
            ("1.50", "months", "1.5"),
        ],
    )
    def test_one_spelling_per_number(self, value: str, unit: str, canonical: str) -> None:
        assert extract_b._canonical(value, unit) == canonical


def test_the_same_company_guard_is_per_interval() -> None:
    """D32: replay lists several models per route, so `run_all` compares the two readings of
    each interval, not every model either route could replay."""
    Pipeline._refuse_same_company("claude-cli:claude-opus-5-5", "gpt-5", "x@2021-03-29")
    Pipeline._refuse_same_company("gpt-5.5-2026-04-23", "google/gemini-2.5-pro", "x@2021-03-29")
    with pytest.raises(ExtractionError, match="share a company"):
        Pipeline._refuse_same_company("gpt-5.5-2026-04-23", "gpt-5", "x@2021-03-29")
