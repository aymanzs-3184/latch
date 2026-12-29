"""D21 — recorded legal resolutions, and the generator fixes that go with them.

Structural resolutions, displaced periods and split points (`rulegen/resolutions.py`); the
majority quote in route A's vote; the fuller V10 premise; the independent second copy for V7;
V8's acceptance of a date the law states; and the Colab/replay hooks in `extract_a`.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import docx
import pytest

from latch.legal.normalise import normalise
from rulegen import resolutions
from rulegen.compile import (
    RuleVersion,
    apply_displacements,
    decide_enabled,
    evidence_json,
    merge_equal_params,
)
from rulegen.discover import RuleTargetSpec, load_targets
from rulegen.extract_a import company, vote
from rulegen.intervals import Boundary
from rulegen.resolutions import (
    Displacement,
    Grounding,
    ResolutionError,
    Resolutions,
    StructuralResolution,
)
from rulegen.schema import ParamValue, Quote, RuleExtraction
from rulegen.tests.conftest import ACT, build_corpus, section
from rulegen.tests.test_compile import iv, result
from rulegen.verify import REQUIRED_FOR_VERIFIED, CheckResult, CheckSet, dates, entailment
from rulegen.verify.committed import stated_dates
from rulegen.verify.text_copies import compare_independent, docx_paragraphs, section_regions

ROOT = Path(__file__).resolve().parents[2]


def _quote(section_id: str, text: str, label: str = "002") -> Quote:
    return Quote(act_id=ACT, section_id=section_id, version_label=label, text=text)


# ---- route A: the majority quote -------------------------------------------------------


def _reading(section_id: str, text: str) -> RuleExtraction:
    return RuleExtraction(
        rule_id="vic.bond.lodgement",
        interval_id="i",
        params=[
            ParamValue(
                name="lodge_within_business_days",
                value="10",
                unit="business_days",
                quote=_quote(section_id, text),
            )
        ],
        rule_applies=True,
        structural_change=False,
    )


class TestMajorityQuote:
    def test_the_quote_most_agreeing_samples_gave_wins_over_the_first_sample(self) -> None:
        """Bond lodgement 2011-09-01: sample 0 quoted the wrong passage (s405); samples 1 and 2
        quoted s406. All three read 10, so the value was never in doubt — its quote was."""
        request = SimpleNamespace(
            params=[("lodge_within_business_days", "business_days")], interval_id="i"
        )
        readings = [
            _reading("405", "A landlord who receives a bond must at the time the bond is paid-"),
            _reading("406", "within 10 business days after the bond is received"),
            _reading("406", "within 10 business days after the bond is received"),
        ]
        consensus, agreement = vote(SimpleNamespace(rule_id="r"), request, readings)  # type: ignore[arg-type]
        assert consensus is not None
        assert agreement == {"lodge_within_business_days": 3}
        quote = consensus.params[0].quote
        assert quote is not None
        assert quote.section_id == "406"

    def test_a_tie_keeps_the_earliest_sample(self) -> None:
        request = SimpleNamespace(
            params=[("lodge_within_business_days", "business_days")], interval_id="i"
        )
        readings = [_reading("406", "within 10 business days"), _reading("405", "10 days")]
        consensus, _ = vote(SimpleNamespace(rule_id="r"), request, readings)  # type: ignore[arg-type]
        assert consensus is not None
        assert consensus.params[0].quote is not None
        assert consensus.params[0].quote.section_id == "406"


class TestCompanies:
    @pytest.mark.parametrize(
        ("model", "vendor"),
        [
            ("qwen2.5:7b", "alibaba"),
            ("Qwen/Qwen2.5-7B-Instruct", "alibaba"),
            ("google/gemma3:12b", "google"),
            ("gemma3:12b", "google"),
            ("phi4", "microsoft"),
            ("gpt-5.5-2026-04-23", "openai"),
            ("claude-code-session:claude-opus-5", "anthropic"),
        ],
    )
    def test_open_models_belong_to_the_company_that_trained_them(
        self, model: str, vendor: str
    ) -> None:
        """V5 needs two different companies; two Qwen sizes are one company, not two."""
        assert company(model) == vendor


# ---- split points and displaced periods ------------------------------------------------


class TestSplitAndGaps:
    def test_split_at_starts_a_new_version_even_when_values_match(self) -> None:
        a, b = iv("2011-01-01", "2019-04-03"), iv("2019-04-03", "2021-03-29")
        extractions = {
            a.interval_id: result(a.interval_id, "350.00"),
            b.interval_id: result(b.interval_id, "350.00"),
        }
        assert len(merge_equal_params([a, b], extractions)) == 1
        assert len(merge_equal_params([a, b], extractions, split_at=[date(2019, 4, 3)])) == 2

    def test_a_gap_in_the_timeline_ends_a_version(self) -> None:
        a, b = iv("2011-01-01", "2020-03-29"), iv("2021-03-28", "2021-03-29")
        extractions = {
            a.interval_id: result(a.interval_id, "350.00"),
            b.interval_id: result(b.interval_id, "350.00"),
        }
        merged = merge_equal_params([a, b], extractions)
        assert [(r.start, m[-1].end) for r, m in merged] == [
            (date(2011, 1, 1), date(2020, 3, 29)),
            (date(2021, 3, 28), date(2021, 3, 29)),
        ]

    def test_a_displaced_period_is_cut_out_of_an_interval(self) -> None:
        corpus = build_corpus()
        window = _covid_window()
        whole = iv("2011-01-01", "2021-03-29")
        parts = apply_displacements([whole], [window], corpus)
        assert [(p.start, p.end) for p in parts] == [
            (date(2011, 1, 1), date(2020, 3, 29)),
            (date(2021, 3, 28), date(2021, 3, 29)),
        ]
        assert all(p.interval_id == whole.interval_id for p in parts)

    def test_the_part_after_the_window_names_the_instrument_commencing_then(self) -> None:
        corpus = build_corpus()
        window = dataclasses.replace(_covid_window(), end=date(2021, 3, 29))
        parts = apply_displacements([iv("2011-01-01", None)], [window], corpus)
        assert parts[-1].start == date(2021, 3, 29)
        assert parts[-1].boundary == Boundary(act_id=ACT, version_no=2, version_label="002")

    def test_intervals_outside_the_window_are_untouched(self) -> None:
        before = iv("2011-01-01", "2020-03-29")
        assert apply_displacements([before], [_covid_window()], build_corpus()) == [before]


def _covid_window() -> Displacement:
    return Displacement(
        start=date(2020, 3, 29),
        end=date(2021, 3, 28),
        by=(ACT, "539"),
        groundings=(
            Grounding(
                act_id=ACT,
                section_id="535",
                version_label="001",
                text="taken always to have had effect on and after 29 March 2020",
            ),
            Grounding(
                act_id=ACT,
                section_id="615",
                version_label="001",
                text="This Part is repealed on- (a) 28 March 2021",
            ),
        ),
        principle="lex specialis",
        reason="test",
    )


class TestGrounding:
    def test_date_in_words_matches_victorian_style(self) -> None:
        assert resolutions.date_in_words(date(2020, 3, 29)) == "29 March 2020"
        assert resolutions.date_in_words(date(2021, 3, 1)) == "1 March 2021"

    def test_a_bound_stated_by_its_passage_is_grounded(self) -> None:
        stated = resolutions.grounded_dates([_covid_window()])
        assert set(stated) == {date(2020, 3, 29), date(2021, 3, 28)}

    def test_passages_must_be_verbatim_law(self) -> None:
        corpus = build_corpus(
            {
                (ACT, "001"): [
                    section(
                        ACT,
                        "001",
                        "535",
                        "When does this Part have effect?",
                        "This Part has effect and is taken always to have had effect on "
                        "and after 29 March 2020.",
                    ),
                    section(
                        ACT,
                        "001",
                        "615",
                        "Repeal of Part",
                        "This Part is repealed on-\n(a) 28 March 2021; or",
                    ),
                ]
            }
        )
        known = set(corpus.commencement_dates())
        assert resolutions.grounding_problems([_covid_window()], corpus, known) == []
        forged = dataclasses.replace(
            _covid_window(),
            groundings=(
                Grounding(
                    act_id=ACT,
                    section_id="535",
                    version_label="001",
                    text="taken always to have had effect on and after 1 March 2020",
                ),
            ),
        )
        problems = resolutions.grounding_problems([forged], corpus, known)
        assert any("not verbatim" in p for p in problems)
        assert any("2020-03-29" in p for p in problems)

    def test_v8_accepts_a_stated_date_and_still_rejects_any_other(self) -> None:
        corpus = build_corpus()
        cut = dataclasses.replace(iv("2011-01-01", "2020-03-29"), boundary=Boundary(ACT, 1, "001"))
        stated = resolutions.grounded_dates([_covid_window()])
        assert all(r.ok for r in dates.check_interval(cut, corpus, grounded=stated))
        typo = dataclasses.replace(cut, end=date(2020, 3, 30))
        outcomes = [r.outcome for r in dates.check_interval(typo, corpus, grounded=stated)]
        assert "failed" in outcomes


# ---- structural resolutions ------------------------------------------------------------


def _version(structural_quotes: list[Quote], res: Resolutions) -> RuleVersion:
    interval = iv("2021-03-29", None)
    route = result(interval.interval_id, "900.00", structural=True)
    extraction = route.consensus
    assert extraction is not None
    extraction = extraction.model_copy(update={"structural_quotes": structural_quotes})
    checks = CheckSet()
    for param in ("rent_threshold", "cap_months"):
        for check in REQUIRED_FOR_VERIFIED:
            checks.add(CheckResult(check, check, "passed", "", param))
    return RuleVersion(
        rule_id="vic.bond.maximum",
        version=1,
        effective_from=interval.start,
        effective_to=None,
        act_version=2,
        boundary=interval.boundary,
        extraction=extraction,
        checks=checks,
        intervals=(interval,),
        route_a=route,
        resolutions=res,
    )


ORDER = "unless an order is in force under section 33"
RESIDENCE = "Subsection (1) does not apply to a tenancy agreement relating to premises"


def _resolution(contains: str) -> StructuralResolution:
    return StructuralResolution(
        act_id=ACT,
        section_id="31",
        contains=contains,
        treatment="exception_outside_lease",
        principle="onus on the party relying on an exception",
        reason="test",
    )


class TestStructuralResolutions:
    def test_a_flag_whose_every_quote_is_resolved_does_not_block(self) -> None:
        quotes = [_quote("31", f"(a) one month, {ORDER}; or")]
        version = _version(quotes, Resolutions(structural=(_resolution(ORDER),), resolved_by="t"))
        enabled, reasons = decide_enabled(version)
        assert enabled, reasons

    def test_one_unresolved_quote_keeps_the_rule_off(self) -> None:
        quotes = [_quote("31", ORDER), _quote("31", RESIDENCE)]
        version = _version(quotes, Resolutions(structural=(_resolution(ORDER),)))
        enabled, reasons = decide_enabled(version)
        assert not enabled
        assert any(r.startswith("structural_change") and "s31" in r for r in reasons)

    def test_a_flag_with_no_quotes_cannot_be_resolved(self) -> None:
        version = _version([], Resolutions(structural=(_resolution(ORDER),)))
        assert not decide_enabled(version)[0]

    def test_a_resolution_for_another_section_does_not_match(self) -> None:
        quotes = [_quote("33", ORDER)]
        version = _version(quotes, Resolutions(structural=(_resolution(ORDER),)))
        assert not decide_enabled(version)[0]

    def test_the_evidence_records_who_resolved_what_and_why(self) -> None:
        quotes = [_quote("31", ORDER)]
        res = Resolutions(structural=(_resolution(ORDER),), resolved_by="claude (AI analysis)")
        payload = evidence_json(_version(quotes, res), enabled=True, reasons=[])
        assert '"resolved_by": "claude (AI analysis)"' in payload
        assert '"treatment": "exception_outside_lease"' in payload

    def test_an_unknown_treatment_is_refused(self) -> None:
        entry = {
            "structural_resolutions": [
                {
                    "act_id": ACT,
                    "section_id": "31",
                    "contains": "x",
                    "treatment": "ignore",
                    "principle": "p",
                    "reason": "r",
                }
            ]
        }
        with pytest.raises(ResolutionError, match="unknown treatment"):
            resolutions.parse(entry, "")


# ---- V10: the fuller premise -----------------------------------------------------------


class TestPremise:
    def test_a_subsection_qualifying_another_gets_that_subsection_in_front(self) -> None:
        """ "(3) Subsection (1) does not apply if the rent … exceeds $350" says nothing about a
        bond on its own; with s 31(1) in front of it, the judge can see what it qualifies."""
        corpus = build_corpus()
        quote = Quote(act_id=ACT, section_id="31", version_label="001", text="$350")
        text = entailment.premise(quote, corpus, date(2011, 1, 1), ACT)
        assert text.startswith("(1) A person must not accept a bond")
        assert text.endswith("exceeds $350.")

    def test_a_self_standing_subsection_is_unchanged(self) -> None:
        corpus = build_corpus()
        quote = Quote(act_id=ACT, section_id="31", version_label="001", text="for one month")
        text = entailment.premise(quote, corpus, date(2011, 1, 1), ACT)
        assert text.startswith("(1) A person must not accept a bond")
        assert "Subsection (1)" not in text


# ---- V7: the independent second copy ---------------------------------------------------


PARAGRAPHS = [
    ("TOC3", "406 Duty to pay bond to Authority"),
    ("TOC3", "407 Receipt for bond"),
    ("DraftHeading1", "406 Duty to pay bond to Authority"),
    ("SideNote", "S. 406 amended by No. 1/2000"),
    ("DraftHeading2", "(1) If a landlord receives a bond, the landlord must, within 10 business"),
    ("DraftHeading2", "days after the bond is received, give the bond to the Authority."),
    ("Stars", "* * * * *"),
    ("DraftHeading1", "407 Receipt for bond"),
    ("DraftHeading2", "(1) The Authority must give a receipt."),
]
BODY = (
    "(1) If a landlord receives a bond, the landlord must, within 10 business days after the "
    "bond is received, give the bond to the Authority.\n*****"
)


class TestIndependentCopy:
    def test_the_body_region_is_found_and_the_toc_entry_skipped(self) -> None:
        regions = list(section_regions(PARAGRAPHS, "406", "Duty to pay bond to Authority"))
        assert len(regions) == 1
        assert regions[0][0].startswith("S. 406 amended")
        assert compare_independent(BODY, regions[0])

    def test_a_dropped_word_fails(self) -> None:
        region = next(section_regions(PARAGRAPHS, "406", "Duty to pay bond to Authority"))
        assert not compare_independent(BODY.replace("10 business", "10"), region)

    def test_text_from_the_next_section_does_not_count(self) -> None:
        region = next(section_regions(PARAGRAPHS, "406", "Duty to pay bond to Authority"))
        assert not compare_independent("(1) The Authority must give a receipt.", region)

    def test_paragraphs_and_tables_are_read_from_the_raw_xml(self, tmp_path: Path) -> None:
        document = docx.Document()
        document.add_paragraph("31\tWhat is the maximum bond?")
        document.add_paragraph("(1) A person must not accept a bond.")
        table = document.add_table(rows=1, cols=2)
        table.rows[0].cells[0].text = "Item 1"
        table.rows[0].cells[1].text = "$350"
        path = tmp_path / "v001.docx"
        document.save(str(path))
        texts = [t for _, t in docx_paragraphs(path)]
        assert "31 What is the maximum bond?" in texts
        assert "Item 1 | $350" in texts


# ---- targets.yaml ----------------------------------------------------------------------


class TestTargetsFile:
    def test_resolutions_load_with_the_rule(self, tmp_path: Path) -> None:
        targets = tmp_path / "targets.yaml"
        targets.write_text(
            "resolved_by: tester\n"
            "rules:\n"
            "  vic.rent_increase.frequency:\n"
            "    seeds: [{act_id: a, section_id: '44'}]\n"
            "    split_at: ['2019-04-03']\n"
            "    acknowledged: {'a/34A': 'bond, not rent'}\n"
            "    displaced_periods:\n"
            "      - from: 2020-03-29\n"
            "        to: 2021-03-28\n"
            "        by: {act_id: a, section_id: '539'}\n"
            "        grounding:\n"
            "          - {act_id: a, section_id: '535', version_label: '092',\n"
            "             text: 'on and after 29 March 2020'}\n"
            "          - {act_id: a, section_id: '615', version_label: '092',\n"
            "             text: 'repealed on- (a) 28 March 2021'}\n"
            "        principle: p\n"
            "        reason: r\n",
            encoding="utf-8",
        )
        spec = load_targets(targets)["vic.rent_increase.frequency"]
        assert spec.resolutions.split_at == (date(2019, 4, 3),)
        assert spec.resolutions.resolved_by == "tester"
        assert "a/34A" in spec.acknowledged
        assert stated_dates(targets) == {date(2020, 3, 29), date(2021, 3, 28)}

    def test_the_committed_targets_file_parses(self) -> None:
        specs = load_targets(ROOT / "rulegen" / "targets.yaml")
        assert all(isinstance(s, RuleTargetSpec) for s in specs.values())

    @pytest.mark.slow
    def test_every_committed_resolution_is_grounded_in_the_real_text(self, real_corpus) -> None:  # type: ignore[no-untyped-def]
        """Each `contains` is verbatim in its provision in SOME version, and each displaced
        period's (and in-force window's) passages are verbatim in the version they name."""
        specs = load_targets(ROOT / "rulegen" / "targets.yaml")
        known = set(real_corpus.commencement_dates())
        for spec in specs.values():
            res = spec.resolutions
            assert resolutions.grounding_problems(res.windows, real_corpus, known) == []
            for r in res.structural:
                needle = _flat(r.contains)
                found = any(
                    needle in _flat(sec.body)
                    for v in real_corpus.versions(r.act_id)
                    if (sec := real_corpus.sections(r.act_id, v.version_label).get(r.section_id))
                )
                assert found, f"{spec.rule_id}: {r.act_id} s{r.section_id} {r.contains!r}"


def _flat(text: str) -> str:
    return " ".join(normalise(text).split())
