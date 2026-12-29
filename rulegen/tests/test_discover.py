"""RG3 — target discovery: seeds, renumbering, cross-references, the keyword sweep.

Each test names the thing that goes wrong without it, because every one of these behaviours was
written in response to a real wrong answer from the real corpus.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from rulegen.corpus import Corpus, principal_acts, regulation_ids
from rulegen.discover import (
    MIN_KEYWORDS,
    RENUMBER_THRESHOLD,
    ParamSpec,
    RuleTargetSpec,
    Seed,
    act_citations,
    discover_on,
    discover_rule,
    load_targets,
    read_snapshots,
    write_snapshots,
)
from rulegen.tests.conftest import (
    ACT,
    REG_NEW,
    REG_OLD,
    FakeCorpus,
    build_corpus,
    meta,
    section,
)

ROOT = Path(__file__).resolve().parents[2]
TARGETS = ROOT / "rulegen" / "targets.yaml"
SOURCES = ROOT / "rulegen" / "sources.yaml"


class TestTargetsYaml:
    def test_the_real_targets_file_loads(self) -> None:
        specs = load_targets(TARGETS)
        assert set(specs) == {
            "vic.bond.maximum",
            "vic.rent_increase.notice_period",
            "vic.rent_increase.frequency",
            "vic.bond.lodgement",
            "vic.rent_increase.covid_suspension",
            # D32: rules on the lease's own terms.
            "vic.bond.not_lodged",
            "vic.rent.advance",
            "vic.rent_increase.term_frequency",
            "vic.rent_increase.term_notice",
        }

    def test_every_rule_declares_at_least_one_param_with_a_unit(self) -> None:
        """...unless it is parameter-less (P2.1), which only a rule whose provision is the whole
        test may be, and then it must be bounded by an in-force window (the COVID-19 rule) or
        test a term the lease states (D32: `inputs.stated` in its template, vic.bond.not_lodged)."""
        for rule_id, spec in load_targets(TARGETS).items():
            if spec.parameterless:
                template = (ROOT / "rulegen" / spec.template).read_text(encoding="utf-8")
                assert spec.resolutions.in_force is not None or "  stated: [" in template, rule_id
                continue
            for param in spec.params:
                assert param.unit in {"AUD_per_week", "days", "weeks", "months", "business_days"}

    def test_exclude_parts_spells_out_specialist_disability_accommodation(self) -> None:
        """ "SDA" is not a substring of the Part's real title, so the abbreviation alone would
        let Part 12A's parallel "Notice of increase in rent" into the rent-increase rules."""
        for spec in load_targets(TARGETS).values():
            assert "specialist disability accommodation" in spec.exclude_parts

    def test_every_template_named_in_targets_exists(self) -> None:
        for rule_id, spec in load_targets(TARGETS).items():
            assert (ROOT / "rulegen" / spec.template).is_file(), rule_id


class TestSeeds:
    def test_a_seed_that_exists_is_found_directly(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        snapshot = discover_on(bond_spec, corpus, date(2015, 1, 1))
        found = {(t.act_id, t.section_id): t for t in snapshot.targets}
        assert "seed" in found[(ACT, "31")].via

    def test_via_records_every_route_that_reached_a_target(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """s 31 cites s 33 and s 33 cites s 31 back, so s 31 is reached as a seed *and* by
        reference. Keeping both is what lets the report say how a provision was found."""
        snapshot = discover_on(bond_spec, corpus, date(2015, 1, 1))
        found = {(t.act_id, t.section_id): t for t in snapshot.targets}
        assert found[(ACT, "31")].via == (f"ref:{ACT}/33", "seed")

    def test_an_instrument_not_yet_in_force_is_not_a_missing_seed(self, corpus: FakeCorpus) -> None:
        """A regulation that commences later is absent, not lost. Treating it as a missing seed
        would mark every pre-commencement period `no_source` and suppress the whole rule."""
        spec = RuleTargetSpec(
            rule_id="vic.bond.maximum",
            seeds=(Seed(ACT, "31"), Seed(REG_NEW, "17")),
            params=(ParamSpec("rent_threshold", "AUD_per_week"),),
        )
        snapshot = discover_on(spec, corpus, date(2015, 1, 1))
        assert snapshot.missing_seeds == ()
        assert snapshot.no_source is False

    def test_a_date_before_any_version_has_no_source(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        snapshot = discover_on(bond_spec, corpus, date(1999, 1, 1))
        assert snapshot.no_source
        assert snapshot.sha_tuple == ()


class TestCrossReferences:
    def test_a_numbered_reference_is_followed_within_the_same_instrument(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        snapshot = discover_on(bond_spec, corpus, date(2015, 1, 1))
        found = {(t.act_id, t.section_id): t for t in snapshot.targets}
        assert (ACT, "33") in found
        assert f"ref:{ACT}/31" in found[(ACT, "33")].via

    def test_the_prescribed_amount_reaches_the_regulation_that_prescribes_it(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """The checkpoint. s 31(3) says "the prescribed amount" and names no number; the hop runs
        backwards, finding the regulation that names section 31."""
        snapshot = discover_on(
            bond_spec, corpus, date(2022, 1, 1), regulation_ids=[REG_OLD, REG_NEW]
        )
        found = {(t.act_id, t.section_id): t for t in snapshot.targets}
        assert (REG_NEW, "17") in found
        assert f"prescribed:{ACT}/31" in found[(REG_NEW, "17")].via

    def test_the_prescribed_hop_rejects_a_regulation_that_prescribes_for_another_section(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """reg 78 has the same heading and the same $900 as reg 17 but serves s 206K — the site
        agreement regime. Taking it would give the right number for the wrong reason, and would
        give the wrong number the day the two diverge."""
        snapshot = discover_on(
            bond_spec, corpus, date(2022, 1, 1), regulation_ids=[REG_OLD, REG_NEW]
        )
        assert (REG_NEW, "78") not in {(t.act_id, t.section_id) for t in snapshot.targets}

    def test_of_the_act_in_a_regulation_resolves_to_its_principal_act_only(
        self, corpus: FakeCorpus
    ) -> None:
        """Without `principal_acts`, "section 31 of the Act" inside a regulation resolved against
        every Act in the corpus and dragged in s 31 of the Interpretation of Legislation Act."""
        spec = RuleTargetSpec(
            rule_id="vic.bond.maximum",
            seeds=(Seed(REG_NEW, "17"),),
            params=(ParamSpec("rent_threshold", "AUD_per_week"),),
            follow_refs=1,
        )
        with_map = discover_on(
            spec,
            corpus,
            date(2022, 1, 1),
            regulation_ids=[REG_NEW],
            principal_acts={REG_NEW: ACT},
        )
        assert (ACT, "31") in {(t.act_id, t.section_id) for t in with_map.targets}

        without_map = discover_on(
            spec, corpus, date(2022, 1, 1), regulation_ids=[REG_NEW], principal_acts={}
        )
        assert (ACT, "31") not in {(t.act_id, t.section_id) for t in without_map.targets}

    def test_follow_refs_zero_follows_nothing(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        spec = RuleTargetSpec(
            rule_id=bond_spec.rule_id,
            seeds=bond_spec.seeds,
            params=bond_spec.params,
            follow_refs=0,
        )
        snapshot = discover_on(spec, corpus, date(2015, 1, 1))
        assert {(t.act_id, t.section_id) for t in snapshot.targets} == {(ACT, "31")}


class TestExcludedParts:
    def test_a_parallel_provision_in_an_excluded_part_is_never_a_target(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        snapshot = discover_on(bond_spec, corpus, date(2015, 1, 1))
        assert (ACT, "90") not in {(t.act_id, t.section_id) for t in snapshot.targets}

    def test_an_excluded_part_is_also_kept_out_of_the_candidate_sweep(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        snapshot = discover_on(bond_spec, corpus, date(2015, 1, 1))
        assert not any("s90" in c for c in snapshot.unexpected_candidates)


SITE_PART = "Part 4A-Site agreements and site-tenant owned dwellings"
# s 206K: the site-agreement section the fixture's reg 78 serves.
S206K = section(
    ACT,
    "002",
    "206K",
    "Maximum bond under a site agreement",
    "Subsection (1) does not apply if the rent exceeds the prescribed amount.",
    part=SITE_PART,
)


class TestRegulationParts:
    """The Regulations' DOCX carries no Part labels, so a regulation inherits the Parts of the
    Act sections it cites. Before this, reg 78 (the site-agreement copy of the bond threshold)
    and every rooming-house / caravan-park / site-agreement rent-increase form reached the
    keyword sweep and blocked `machine_verified` for good."""

    @staticmethod
    def candidates(
        corpus: FakeCorpus,
        exclude_parts: tuple[str, ...] = ("rooming house", "site agreement"),
        acts: dict[str, str] | None = None,
    ) -> list[str]:
        spec = RuleTargetSpec(
            rule_id="vic.bond.maximum",
            seeds=(Seed(ACT, "31"),),
            params=(ParamSpec("rent_threshold", "AUD_per_week"),),
            keywords=("bond", "rent"),
            follow_refs=2,
            exclude_parts=exclude_parts,
        )
        snapshot = discover_on(
            spec,
            corpus,
            date(2022, 1, 1),
            regulation_ids=[REG_OLD, REG_NEW],
            principal_acts={REG_NEW: ACT, REG_OLD: ACT} if acts is None else acts,
        )
        assert (REG_NEW, "17") in {t.key for t in snapshot.targets}  # the real source stays
        return list(snapshot.unexpected_candidates)

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("For the purposes of section 31(3) of the Act, the prescribed amount", ("31",)),
            ("For the purposes of section 206K(2) of the Act", ("206K",)),
            ("section 206SA(5)(a) of the Act", ("206SA",)),
            ("Sections 34(1)(a) and 40 of the Act", ("34", "40")),
            ("section 152(1) and (2) of the Act", ("152",)),
            ("sections 152(1) and 152(2) of the Act", ("152",)),
            ("section 44(1) of the principal Act", ("44",)),
            ("section 3 of the Interpretation of Legislation Act 1984", ()),
            ("regulation 17 applies", ()),
        ],
    )
    def test_act_citations_reads_the_real_citation_shapes(
        self, text: str, expected: tuple[str, ...]
    ) -> None:
        assert act_citations(text) == expected

    def test_a_regulation_serving_an_excluded_part_is_not_a_candidate(self) -> None:
        corpus = build_corpus({(ACT, "002"): [S206K]})
        assert not any("s78" in c for c in self.candidates(corpus))

    def test_a_cited_section_missing_from_the_corpus_keeps_the_regulation_in(self) -> None:
        """An unplaceable citation means the Part is unknown, and unknown is never excluded."""
        assert any("s78" in c for c in self.candidates(build_corpus()))

    def test_a_regulation_serving_both_regimes_is_kept(self) -> None:
        """Excluded only when EVERY cited section is in an excluded Part."""
        both = section(
            REG_NEW,
            "001",
            "90",
            "Bond and rent records",
            "For the purposes of sections 31(1) and 206K(2) of the Act, a record is kept.",
            part="",
        )
        corpus = build_corpus({(ACT, "002"): [S206K], (REG_NEW, "001"): [both]})
        assert any("s90" in c for c in self.candidates(corpus))

    def test_without_the_principal_act_nothing_is_inherited(self) -> None:
        corpus = build_corpus({(ACT, "002"): [S206K]})
        assert any("s78" in c for c in self.candidates(corpus, acts={}))

    def test_inheritance_follows_exclude_parts_exactly(self) -> None:
        corpus = build_corpus({(ACT, "002"): [S206K]})
        assert any("s78" in c for c in self.candidates(corpus, exclude_parts=("rooming house",)))


class TestKeywordSweep:
    def test_a_heading_with_enough_keywords_is_a_candidate(self, corpus: FakeCorpus) -> None:
        spec = RuleTargetSpec(
            rule_id="vic.bond.maximum",
            seeds=(Seed(ACT, "33"),),
            params=(ParamSpec("cap_months", "months"),),
            keywords=("bond", "maximum"),
            follow_refs=0,
        )
        snapshot = discover_on(spec, corpus, date(2015, 1, 1))
        assert any("s31" in c for c in snapshot.unexpected_candidates)

    def test_the_sweep_reads_the_heading_not_the_body(self, corpus: FakeCorpus) -> None:
        """Searching bodies flagged 87 provisions for the rent-increase rules, because "rent" and
        "notice" are in hundreds of sections. A gate that is permanently shut says nothing."""
        spec = RuleTargetSpec(
            rule_id="vic.bond.maximum",
            seeds=(Seed(ACT, "31"),),
            params=(ParamSpec("cap_months", "months"),),
            keywords=("tribunal", "order"),  # both in s 33's BODY, neither in its heading
            follow_refs=0,
        )
        snapshot = discover_on(spec, corpus, date(2015, 1, 1))
        assert snapshot.unexpected_candidates == ()

    def test_an_acknowledged_provision_does_not_block(self, corpus: FakeCorpus) -> None:
        spec = RuleTargetSpec(
            rule_id="vic.bond.maximum",
            seeds=(Seed(ACT, "33"),),
            params=(ParamSpec("cap_months", "months"),),
            keywords=("bond", "maximum"),
            follow_refs=0,
            exclude_parts=("rooming house",),
            acknowledged=frozenset({f"{ACT}/31"}),
        )
        assert discover_on(spec, corpus, date(2015, 1, 1)).unexpected_candidates == ()

    def test_no_keywords_means_no_sweep(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        spec = RuleTargetSpec(
            rule_id=bond_spec.rule_id, seeds=bond_spec.seeds, params=bond_spec.params, keywords=()
        )
        assert discover_on(spec, corpus, date(2015, 1, 1)).unexpected_candidates == ()


class TestRenumbering:
    def test_a_renumbered_seed_is_re_found_by_similarity(self) -> None:
        """s 31 becomes s 40 with the same words. Without this the rule would go `no_source` at
        the renumbering and silently stop assessing every lease after it."""
        body = (
            "(1) A person must not accept a bond the total of which exceeds the amount of rent "
            "payable for one month.\n(3) Subsection (1) does not apply if the rent payable for "
            "1 week exceeds $350."
        )
        index = [meta(ACT, "001", "2011-01-01", "2015-01-01"), meta(ACT, "002", "2015-01-01")]
        corpus = FakeCorpus(
            index,
            {
                (ACT, "001"): [section(ACT, "001", "31", "What is the maximum bond?", body)],
                (ACT, "002"): [section(ACT, "002", "40", "What is the maximum bond?", body)],
            },
        )
        spec = RuleTargetSpec(
            rule_id="vic.bond.maximum",
            seeds=(Seed(ACT, "31"),),
            params=(ParamSpec("cap_months", "months"),),
            follow_refs=0,
        )
        snapshot = discover_on(spec, corpus, date(2016, 1, 1))
        found = {(t.act_id, t.section_id): t for t in snapshot.targets}
        assert (ACT, "40") in found
        assert found[(ACT, "40")].via == ("renumbered:31",)
        assert snapshot.renumbered == {f"{ACT}/31": "40"}

    def test_an_unrelated_section_is_not_accepted_as_the_renumbering(self) -> None:
        index = [meta(ACT, "001", "2011-01-01", "2015-01-01"), meta(ACT, "002", "2015-01-01")]
        corpus = FakeCorpus(
            index,
            {
                (ACT, "001"): [
                    section(ACT, "001", "31", "What is the maximum bond?", "Bond rules here.")
                ],
                (ACT, "002"): [
                    section(ACT, "002", "77", "Pets", "A renter may keep a pet with consent.")
                ],
            },
        )
        spec = RuleTargetSpec(
            rule_id="vic.bond.maximum",
            seeds=(Seed(ACT, "31"),),
            params=(ParamSpec("cap_months", "months"),),
            follow_refs=0,
        )
        snapshot = discover_on(spec, corpus, date(2016, 1, 1))
        assert snapshot.no_source
        assert snapshot.missing_seeds == (f"{ACT}/31",)

    def test_the_threshold_is_the_documented_one(self) -> None:
        assert RENUMBER_THRESHOLD == 0.6
        assert MIN_KEYWORDS == 2


class TestSnapshotRoundTrip:
    def test_snapshots_survive_a_write_and_read(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        snaps = discover_rule(bond_spec, corpus, grid=[date(2015, 1, 1), date(2022, 1, 1)])
        path = write_snapshots(bond_spec.rule_id, snaps, tmp_path)
        back = read_snapshots(path)
        assert [s.to_json() for s in back] == [s.to_json() for s in snaps]

    def test_the_file_is_byte_identical_on_a_rewrite(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """V13 depends on every artefact being stable, not just the pack."""
        snaps = discover_rule(bond_spec, corpus, grid=[date(2015, 1, 1)])
        first = write_snapshots(bond_spec.rule_id, snaps, tmp_path).read_bytes()
        second = write_snapshots(bond_spec.rule_id, snaps, tmp_path).read_bytes()
        assert first == second


class TestRealCorpus:
    """The behaviours that only the real instruments can demonstrate."""

    @pytest.mark.slow
    def test_the_bond_rule_reaches_reg_17_through_the_prescribed_amount(
        self, real_corpus: Corpus
    ) -> None:
        """The Phase 2 checkpoint, with reg 17 removed as a seed so only the reference hop can
        find it."""
        spec = RuleTargetSpec(
            rule_id="vic.bond.maximum",
            seeds=(Seed("rta1997vic", "31"),),
            params=(ParamSpec("rent_threshold", "AUD_per_week"),),
            follow_refs=2,
            exclude_parts=load_targets(TARGETS)["vic.bond.maximum"].exclude_parts,
        )
        snapshot = discover_on(
            spec,
            real_corpus,
            date(2024, 3, 1),
            regulation_ids=regulation_ids(SOURCES),
            principal_acts=principal_acts(SOURCES),
        )
        reached = {(t.act_id, t.section_id): t for t in snapshot.targets}
        assert ("rtr2021vic", "17") in reached
        assert "prescribed:rta1997vic/31" in reached[("rtr2021vic", "17")].via
        # And NOT reg 78, which has the identical heading and serves s 206K.
        assert ("rtr2021vic", "78") not in reached

    @pytest.mark.slow
    @pytest.mark.parametrize(
        ("on", "parallel"),
        [
            (date(2024, 3, 1), {"rtr2021vic": {"45", "60", "78", "80", "82"}}),
            (date(2020, 1, 1), {"rtr2019vic": {"16", "20", "26"}}),
            (date(2012, 1, 1), {"rtr2008vic": {"21", "22", "22A", "31", "32", "33"}}),
        ],
    )
    def test_parallel_regime_regulations_never_block_a_rule(
        self, real_corpus: Corpus, on: date, parallel: dict[str, set[str]]
    ) -> None:
        """The Phase 2 false flags: each serves a rooming-house, caravan-park or site-agreement
        section, and inherits that Part. The real sources (reg 17 for the threshold) stay."""
        for rule_id, spec in load_targets(TARGETS).items():
            snapshot = discover_on(
                spec,
                real_corpus,
                on,
                regulation_ids=regulation_ids(SOURCES),
                principal_acts=principal_acts(SOURCES),
            )
            flagged = {c.split(":")[0] for c in snapshot.unexpected_candidates}
            for act_id, regs in parallel.items():
                leaked = {f"{act_id} s{r}" for r in regs} & flagged
                assert not leaked, (rule_id, sorted(leaked))
            if rule_id == "vic.bond.maximum" and on.year >= 2021:
                assert ("rtr2021vic", "17") in {t.key for t in snapshot.targets}

    @pytest.mark.slow
    def test_a_revoked_set_of_regulations_is_not_in_force(self, real_corpus: Corpus) -> None:
        """`versions.json` leaves every instrument's last version open, so without the cessation
        dates the bond threshold would be read out of three generations of Regulations at once."""
        assert real_corpus.version_on("rtr2019vic", date(2020, 1, 1)) is not None
        assert real_corpus.version_on("rtr2019vic", date(2024, 1, 1)) is None
        assert real_corpus.version_on("rtr2008vic", date(2024, 1, 1)) is None
        assert real_corpus.version_on("rtr2021vic", date(2024, 1, 1)) is not None

    @pytest.mark.slow
    def test_the_revocation_chain_is_what_sources_yaml_claims(self, real_corpus: Corpus) -> None:
        index = real_corpus  # cessations were computed when it was opened
        assert index.cessation("rtr2019vic") == date(2021, 3, 29)
        assert index.cessation("rtr2008vic") == date(2019, 4, 3)
        assert index.cessation("rta1997vic") is None
