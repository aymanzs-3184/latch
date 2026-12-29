"""L1 — era boundaries and the renter/tenant vocabulary map."""

from datetime import date, timedelta

import pytest

from latch.contracts.types import Era
from latch.legal.eras import (
    ERA_STARTS,
    LEGACY_TO_MODERN,
    MODERN_TO_LEGACY,
    era_for,
    expand_terms,
    term,
    to_era,
    version_for_era,
)

# The two dates the whole rule pack hangs off (legal.md "Version index").
REFORM_2021 = date(2021, 3, 29)
REFORM_2025 = date(2025, 11, 25)


class TestEraFor:
    @pytest.mark.parametrize(
        ("day", "expected"),
        [
            (date(1998, 7, 1), Era.PRE_2021),
            (date(2019, 6, 30), Era.PRE_2021),
            (REFORM_2021 - timedelta(days=1), Era.PRE_2021),
            (REFORM_2021, Era.FROM_2021),  # boundary day belongs to the NEW era
            (date(2024, 3, 1), Era.FROM_2021),
            (REFORM_2025 - timedelta(days=1), Era.FROM_2021),
            (REFORM_2025, Era.FROM_2025),
            (date(2026, 9, 30), Era.FROM_2025),
        ],
    )
    def test_boundaries(self, day, expected):
        assert era_for(day) is expected

    def test_date_min_is_covered(self):
        assert era_for(date.min) is Era.PRE_2021

    def test_table_is_sorted_and_covers_every_era(self):
        starts = [s for s, _, _ in ERA_STARTS]
        assert starts == sorted(starts)
        assert {e for _, e, _ in ERA_STARTS} == set(Era)

    def test_versions_match_the_act(self):
        assert version_for_era(Era.PRE_2021) is None
        assert version_for_era(Era.FROM_2021) == 98
        assert version_for_era(Era.FROM_2025) == 111


class TestVocabularyTables:
    def test_every_legacy_term_maps_back_to_its_modern_term(self):
        for modern, legacies in MODERN_TO_LEGACY.items():
            for legacy in legacies:
                assert LEGACY_TO_MODERN[legacy] == modern

    def test_tables_are_lower_case(self):
        for modern, legacies in MODERN_TO_LEGACY.items():
            assert modern == modern.lower()
            assert all(legacy == legacy.lower() for legacy in legacies)

    def test_tables_are_read_only(self):
        with pytest.raises(TypeError):
            MODERN_TO_LEGACY["renter"] = ("squatter",)  # type: ignore[index]


class TestToEra:
    @pytest.mark.parametrize(
        ("source", "era", "expected"),
        [
            ("the renter must pay", Era.PRE_2021, "the tenant must pay"),
            ("the tenant must pay", Era.FROM_2021, "the renter must pay"),
            ("the tenant must pay", Era.FROM_2025, "the renter must pay"),
            ("the rental provider agrees", Era.PRE_2021, "the landlord agrees"),
            ("the landlord agrees", Era.FROM_2021, "the rental provider agrees"),
            (
                "this tenancy agreement is made",
                Era.FROM_2021,
                "this residential rental agreement is made",
            ),
            (
                "this residential tenancy agreement is made",
                Era.FROM_2021,
                "this residential rental agreement is made",
            ),
            (
                "this residential rental agreement is made",
                Era.PRE_2021,
                "this tenancy agreement is made",
            ),
        ],
    )
    def test_rewrites_both_directions(self, source, era, expected):
        assert to_era(source, era) == expected

    @pytest.mark.parametrize(
        ("source", "era", "expected"),
        [
            ("Landlord", Era.FROM_2021, "Rental provider"),
            ("Rental provider", Era.PRE_2021, "Landlord"),
            ("LANDLORD", Era.FROM_2021, "RENTAL PROVIDER"),
            ("TENANT", Era.FROM_2021, "RENTER"),
            ("tenant", Era.FROM_2021, "renter"),
            ("Tenancy Agreement", Era.FROM_2021, "Residential Rental Agreement"),
            ("Tenancy agreement", Era.FROM_2021, "Residential rental agreement"),
        ],
    )
    def test_preserves_case(self, source, era, expected):
        assert to_era(source, era) == expected

    @pytest.mark.parametrize(
        ("source", "era", "expected"),
        [
            ("renters", Era.PRE_2021, "tenants"),
            ("tenants", Era.FROM_2021, "renters"),
            ("TENANTS", Era.FROM_2021, "RENTERS"),
            ("landlords", Era.FROM_2021, "rental providers"),
        ],
    )
    def test_preserves_plurals(self, source, era, expected):
        assert to_era(source, era) == expected

    def test_does_not_rewrite_inside_words(self):
        # "tenantable" and "landlordism" are not the party terms.
        assert to_era("tenantable repair", Era.FROM_2021) == "tenantable repair"
        assert to_era("landlordism", Era.FROM_2021) == "landlordism"

    def test_longest_term_wins(self):
        # "residential tenancy agreement" must not be matched as "tenancy agreement"
        # leaving a stray "residential" behind.
        assert (
            to_era("A residential tenancy agreement", Era.FROM_2021)
            == "A residential rental agreement"
        )

    def test_is_idempotent_within_an_era(self):
        once = to_era("The landlord and the tenant", Era.FROM_2021)
        assert to_era(once, Era.FROM_2021) == once

    def test_round_trips_through_the_canonical_legacy_term(self):
        modern = "the renter, the rental provider and the residential rental agreement"
        assert to_era(to_era(modern, Era.PRE_2021), Era.FROM_2021) == modern

    def test_terms_identical_in_both_eras_are_untouched(self):
        assert to_era("the rented premises", Era.PRE_2021) == "the rented premises"
        assert to_era("the rented premises", Era.FROM_2021) == "the rented premises"

    def test_leaves_surrounding_text_alone(self):
        source = "Section 31: the renter (see cl. 4.2) pays $2,686.67 on 2024-03-01."
        assert to_era(source, Era.PRE_2021) == (
            "Section 31: the tenant (see cl. 4.2) pays $2,686.67 on 2024-03-01."
        )

    def test_empty_text(self):
        assert to_era("", Era.FROM_2021) == ""


class TestExpandTerms:
    def test_includes_both_vocabularies(self):
        assert expand_terms("the renter") == {"renter", "tenant"}
        assert expand_terms("the tenant") == {"renter", "tenant"}

    def test_all_variants_of_a_multi_term_entry(self):
        assert expand_terms("a tenancy agreement") == {
            "residential rental agreement",
            "tenancy agreement",
            "residential tenancy agreement",
        }

    def test_collects_every_term_in_the_text(self):
        assert expand_terms("the landlord and the renter") == {
            "renter",
            "tenant",
            "rental provider",
            "landlord",
        }

    def test_plurals_fold_to_the_singular(self):
        assert expand_terms("renters") == {"renter", "tenant"}

    def test_case_insensitive(self):
        assert expand_terms("The LANDLORD") == {"rental provider", "landlord"}

    def test_no_terms(self):
        assert expand_terms("the bond is $2,000") == set()


class TestTerm:
    @pytest.mark.parametrize(
        ("key", "era", "expected"),
        [
            ("renter", Era.PRE_2021, "tenant"),
            ("renter", Era.FROM_2021, "renter"),
            ("renter", Era.FROM_2025, "renter"),
            ("rental_provider", Era.PRE_2021, "landlord"),
            ("rental_provider", Era.FROM_2021, "rental provider"),
            ("agreement", Era.PRE_2021, "tenancy agreement"),
            ("agreement", Era.FROM_2021, "residential rental agreement"),
        ],
    )
    def test_display_words(self, key, era, expected):
        assert term(key, era) == expected

    def test_agrees_with_to_era(self):
        for era in Era:
            assert to_era("renter", era) == term("renter", era)
            assert to_era("rental provider", era) == term("rental_provider", era)
