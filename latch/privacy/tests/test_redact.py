"""P1 — detectors, both eras' labels, the never-redact guard, placeholders, rejoin.

Each test is a plausible wrong answer the redactor must not give.
"""

from __future__ import annotations

import pytest
from pydantic import TypeAdapter

from latch.contracts import FIXTURES_DIR, PageText, Word
from latch.privacy.placeholders import Placeholders, norm
from latch.privacy.redact import RuleBasedRedactor, layout, rejoin
from latch.privacy.tests.helpers import page_from_lines


def _redact(*lines: str, redact_addresses: bool = False) -> str:
    redactor = RuleBasedRedactor(redact_addresses=redact_addresses)
    return redactor.redact([page_from_lines(lines)]).pages[0].text


def _fixture_pages() -> list[PageText]:
    raw = (FIXTURES_DIR / "pages.json").read_text(encoding="utf-8")
    return TypeAdapter(list[PageText]).validate_json(raw)


class TestRejoin:
    def test_layout_reproduces_the_fixture_text_exactly(self) -> None:
        """`_rejoin` must agree with extraction/text_layer.py, or locate.py's verbatim
        cross-check reads a different string from the one the extractor saw."""
        for page in _fixture_pages():
            assert layout(page).text == page.text

    def test_rejoin_is_the_inverse_of_layout(self) -> None:
        page = page_from_lines(["one two", "three"])
        lay = layout(page)
        assert rejoin([w.text for w in page.words], lay.seps) == "one two\nthree"

    def test_a_page_whose_text_disagrees_falls_back_to_word_tops(self) -> None:
        page = page_from_lines(["Renter: Alex Example", "Bond: $500.00"])
        broken = page.model_copy(update={"text": "something else entirely"})
        assert layout(broken).text == "Renter: Alex Example\nBond: $500.00"

    def test_an_untouched_page_is_returned_unchanged(self) -> None:
        page = page_from_lines(["Rent: $520.00 per week"])
        assert RuleBasedRedactor().redact([page]).pages[0] == page

    def test_a_placeholder_keeps_the_segmenters_layout_hints(self) -> None:
        """The segmenter cuts clauses on paragraph ids and bold headings (contract 1.3.0);
        a redacted name must not lose them."""
        page = page_from_lines(["Renter: Alex Example"])
        words = tuple(w.model_copy(update={"bold": True, "paragraph": 7}) for w in page.words)
        out = RuleBasedRedactor().redact([page.model_copy(update={"words": words})]).pages[0]
        placeholder = next(w for w in out.words if w.text.startswith("[PERSON"))
        assert placeholder.paragraph == 7
        assert placeholder.bold


class TestPerson:
    @pytest.mark.parametrize(
        "line",
        [
            "Renter's name: Alex Example",
            "Rental provider's name: Alex Example",
            "Renter's full name: Alex Example",
            "Tenant's name: Alex Example",  # pre-2021 vocabulary
            "Landlord's name: Alex Example",
            "Name of landlord's agent: Alex Example",
            "Agent's full name: Alex Example",
            "Witness: Alex Example",
            "Renter: Alex Example",
            "Landlord: Alex Example",
            "Tenant(s): Alex Example",
            "Name: Alex Example",
            "Account name: Alex Example",
            "Managing agent: Alex Example",
            "Signed by the tenant: Alex Example",
        ],
    )
    def test_both_eras_labels(self, line: str) -> None:
        assert "Alex Example" not in _redact(line)
        assert "[PERSON_1]" in _redact(line)

    def test_label_with_the_value_on_the_next_line(self) -> None:
        """The prescribed form puts the label and the value in different cells."""
        out = _redact("Renter's name", "Nguyen Thi Lan", "Phone: 0412 345 678")
        assert "Nguyen Thi Lan" not in out
        assert out.startswith("Renter's name\n[PERSON_1]\n")

    def test_the_next_line_is_not_taken_unless_it_is_only_a_name(self) -> None:
        out = _redact("Renter's name", "must be given in writing")
        assert out == "Renter's name\nmust be given in writing"

    def test_two_renters_on_one_line_get_two_placeholders(self) -> None:
        out = _redact("Tenant: June Rossi and Arjun Smith")
        assert out == "Tenant: [PERSON_1] and [PERSON_2]"

    def test_the_name_stops_at_the_comma_before_the_address(self) -> None:
        out = _redact("1. Rental provider: Sam Sample, 1 Example Street, Melbourne VIC 3000")
        assert out == "1. Rental provider: [PERSON_1], 1 Example Street, Melbourne VIC 3000"

    def test_the_name_stops_at_the_next_label(self) -> None:
        out = _redact("Landlord's name: Noah Le Phone: 0412 345 678")
        assert out == "Landlord's name: [PERSON_1] Phone: [PHONE_1]"

    @pytest.mark.parametrize(
        "name", ["O'Brien Kowalski", "Mary-Jane Smith-Jones", "Lucas Van der Berg", "J. Citizen"]
    )
    def test_awkward_names(self, name: str) -> None:
        assert name not in _redact(f"Renter: {name}")

    def test_a_role_word_in_prose_is_not_a_label(self) -> None:
        """Without the colon rule, "The renter must..." would redact the next words."""
        line = "The renter must not keep pets without the written consent of the rental provider."
        assert _redact(line) == line

    def test_a_blank_signature_line_redacts_nothing(self) -> None:
        line = "Signature of renter: ________ Date: 1 March 2024"
        assert _redact(line) == line


class TestIdentifiers:
    @pytest.mark.parametrize(
        "phone", ["0412 345 678", "+61 412 345 678", "(03) 9123 4567", "03 9123 4567", "0412345678"]
    )
    def test_phone(self, phone: str) -> None:
        assert _redact(f"Phone: {phone}") == "Phone: [PHONE_1]"

    def test_email_keeps_the_brackets_around_it(self) -> None:
        assert _redact("Contact (alex.example77@mail.example).") == "Contact ([EMAIL_1])."

    def test_passport_needs_its_context(self) -> None:
        assert _redact("Passport number: PA1234567") == "Passport number: [PASSPORT_1]"
        assert _redact("Reference AB1234567 for the gas account") == (
            "Reference AB1234567 for the gas account"
        )

    def test_visa_needs_its_context(self) -> None:
        assert _redact("Visa grant number: 1234567890123") == "Visa grant number: [VISA_1]"
        assert _redact("Meter 1234567890123") == "Meter 1234567890123"

    @pytest.mark.parametrize("dob", ["12/05/1999", "12 May 1999", "1999-05-12"])
    def test_dob_only_after_its_trigger(self, dob: str) -> None:
        assert _redact(f"Date of birth: {dob}") == "Date of birth: [DOB_1]"

    def test_addresses_only_when_switched_on(self) -> None:
        line = "Address for service: 230 Sample Avenue, Melbourne VIC 3000"
        assert _redact(line) == line
        assert _redact(line, redact_addresses=True) == "Address for service: [ADDRESS_1]"


class TestAddresses:
    """P8.2 (D26): the premises address is redacted when `redact_addresses` is on."""

    @pytest.mark.parametrize(
        "label",
        [
            "Address:",
            "address:",  # OCR lower-cased it
            "adaress:",  # OCR misread one letter
            "Address;",  # OCR read the colon as a semicolon
            "Address of the rented premises:",
            "Address of premises",
            "Premises address:",
            "Renter's address:",
            "Address for service:",
        ],
    )
    def test_premises_labels(self, label: str) -> None:
        line = f"{label} 115 Banksia Ave, Clayton VIC 3168"
        assert _redact(line, redact_addresses=True) == f"{label} [ADDRESS_1]"

    def test_prose_about_the_premises_is_not_an_address(self) -> None:
        line = "The premises must be returned clean. The address of the agent is on page 2."
        assert _redact(line, redact_addresses=True) == line

    def test_a_label_ending_its_line_takes_an_address_on_the_next(self) -> None:
        out = _redact("Address of rented premises", "12 Sample St, Carlton VIC 3053",
                      redact_addresses=True)  # fmt: skip
        assert out == "Address of rented premises\n[ADDRESS_1]"

    def test_but_not_a_next_line_that_is_not_an_address(self) -> None:
        lines = ("Address of rented premises", "Length of the agreement")
        assert _redact(*lines, redact_addresses=True) == "\n".join(lines)

    def test_a_labelled_address_is_redacted_where_it_repeats(self) -> None:
        out = _redact("Address: 12 Sample St, Carlton VIC 3053",
                      "Keys for 12 Sample St, Carlton VIC 3053 are with the agent.",
                      redact_addresses=True)  # fmt: skip
        assert "Sample" not in out
        assert out.count("[ADDRESS_1]") == 2

    def test_money_and_dates_on_an_address_line_survive(self) -> None:
        out = _redact("Address: 12 Sample St, Carlton VIC 3053 Rent: $520.00 from 1 March 2024",
                      redact_addresses=True)  # fmt: skip
        assert "$520.00" in out
        assert "1 March 2024" in out
        assert "Sample" not in out

    def test_a_bare_premises_label_with_a_colon(self) -> None:
        out = _redact("Premises: 45 Pine St, Fitzroy VIC 3065", redact_addresses=True)
        assert out == "Premises: [ADDRESS_1]"


class TestTableAndCardLayouts:
    """Parties blocks with no colon, found on the external test leases (T02, D02, L001-L030).
    In `page_from_lines` every space is one column, so a run of spaces is a cell gap."""

    def test_a_table_row_with_no_colon(self) -> None:
        out = _redact("Landlord      Evergreen Capital Ltd",
                      "Tenant      Samantha Cruz",
                      "Property      27/88 La Trobe St, Melbourne VIC 3000",
                      redact_addresses=True)  # fmt: skip
        assert out == "Landlord [PERSON_1]\nTenant [PERSON_2]\nProperty [ADDRESS_1]"

    def test_a_table_row_whose_value_is_not_a_name_is_kept(self) -> None:
        assert _redact("Tenant      must keep the premises clean") == (
            "Tenant must keep the premises clean"
        )

    def test_a_label_and_name_with_no_gap_or_colon(self) -> None:
        out = _redact("Provider and service contact Harper Sloan",
                      "PO Box 202, Carnegie VIC 3163",
                      "Renter Casey Rowan",
                      "Premises 16 Alderleaf Court, Carnegie VIC 3163",
                      redact_addresses=True)  # fmt: skip
        assert out == "\n".join(("Provider and service contact [PERSON_1]", "[ADDRESS_1]",
                                 "Renter [PERSON_2]", "Premises [ADDRESS_2]"))  # fmt: skip

    def test_a_premises_line_needs_a_whole_address(self) -> None:
        line = "Premises 3 and 4 of the schedule are excluded"
        assert _redact(line, redact_addresses=True) == line

    def test_a_wrapped_label_cell(self) -> None:
        out = _redact("Head renter and service      Noah Sinclair",
                      "contact      PO Box 210, Malvern East VIC 3145",
                      redact_addresses=True)  # fmt: skip
        assert out == "Head renter and service [PERSON_1]\ncontact [ADDRESS_1]"

    def test_a_card_with_the_role_under_the_name(self) -> None:
        out = _redact("Morgan Ellis lets the premises to Jordan Avery.",
                      "Morgan Ellis",
                      "Provider and service contact",
                      "PO Box 201, Clayton VIC 3168",
                      "Jordan Avery",
                      "Renter",
                      redact_addresses=True)  # fmt: skip
        assert out == "\n".join(("[PERSON_1] lets the premises to [PERSON_2].",
                                 "[PERSON_1]", "Provider and service contact", "[ADDRESS_1]",
                                 "[PERSON_2]", "Renter"))  # fmt: skip

    def test_a_heading_above_a_role_heading_is_not_a_name(self) -> None:
        lines = ("General Terms", "Renter obligations")
        assert _redact(*lines) == "\n".join(lines)

    def test_a_party_address_after_the_name(self) -> None:
        out = _redact("Rental Provider: Ava Smith, 12 Oak Ave, Carlton VIC 3053",
                      redact_addresses=True)  # fmt: skip
        assert out == "Rental Provider: [PERSON_1], [ADDRESS_1]"


class TestNeverRedactGuard:
    def test_the_six_fields_survive_a_page_full_of_pii(self) -> None:
        lines = [
            "Date of agreement: 1 March 2024",
            "Renter: Alex Example Phone: 0412 345 678",
            "Fixed term agreement. Start date: 15/03/2024 End date: 2025-03-14",
            "Rent: $2,686.67 per calendar month, payable in advance",
            "Bond: $3,500.00 to be lodged with the RTBA",
            "Date of birth: 12/05/1999",
        ]
        out = _redact(*lines)
        for kept in (
            "1 March 2024",
            "15/03/2024",
            "2025-03-14",
            "$2,686.67",
            "per calendar month",
            "$3,500.00",
        ):
            assert kept in out
        assert "12/05/1999" not in out

    def test_a_date_inside_a_label_value_is_not_redacted_as_a_name(self) -> None:
        """A date is never a person, even if a careless label pattern reaches it."""
        assert _redact("Name: 1 March 2024") == "Name: 1 March 2024"

    def test_a_dob_trigger_does_not_reach_money(self) -> None:
        assert _redact("Born on time, rent $500.00 weekly") == "Born on time, rent $500.00 weekly"

    def test_a_date_far_from_the_dob_trigger_is_kept(self) -> None:
        line = (
            "Date of birth is not required by the rental provider and the agreement "
            "starts 1 March 2024"
        )
        assert _redact(line) == line


class TestOcrText:
    """What tesseract makes of a scanned form (found on the corpus scan tier, P4.2)."""

    def test_a_colon_read_as_a_semicolon_still_ends_a_label(self) -> None:
        assert _redact("Name; Alex Example") == "Name; [PERSON_1]"
        assert _redact("Rental provider; Jo Citizen") == "Rental provider; [PERSON_1]"

    @pytest.mark.parametrize("label", ["Date of pirth", "pate of birth", "Date ol birth"])
    def test_a_misread_date_of_birth_label_still_triggers(self, label: str) -> None:
        assert _redact(f"{label}: 11/12/1981") == f"{label}: [DOB_1]"

    def test_a_semicolon_in_prose_with_no_name_after_it_redacts_nothing(self) -> None:
        line = "Notices go to the renter; the rental provider keeps a copy."
        assert _redact(line) == line

    def test_a_labelled_name_is_redacted_where_it_appears_without_its_label(self) -> None:
        """OCR split a form cell from its label, but the signature block names the person."""
        pages = [
            page_from_lines(["1. Rental provider details", "Alex Example", "0412 345 678"]),
            page_from_lines(["Signed by each party:", "Rental provider: Alex Example"], page=2),
        ]
        result = RuleBasedRedactor().redact(pages)
        assert result.pages[0].text == "1. Rental provider details\n[PERSON_1]\n[PHONE_1]"
        assert result.pages[1].text == "Signed by each party:\nRental provider: [PERSON_1]"

    def test_a_single_labelled_word_is_not_propagated(self) -> None:
        """A one-word name ("Rose") could be an ordinary word elsewhere; only full names spread."""
        out = _redact("Witness: Rose", "The garden has a rose bed.")
        assert out == "Witness: [PERSON_1]\nThe garden has a rose bed."


class TestPlaceholders:
    def test_same_person_twice_gets_the_same_placeholder(self) -> None:
        out = _redact("Renter: Alex Example", "Name: ALEX  EXAMPLE,")
        assert out == "Renter: [PERSON_1]\nName: [PERSON_1],"

    def test_different_people_get_different_placeholders(self) -> None:
        assert _redact("Renter: Alex Example", "Witness: Jo Citizen") == (
            "Renter: [PERSON_1]\nWitness: [PERSON_2]"
        )

    def test_numbering_follows_reading_order_across_pages(self) -> None:
        pages = [
            page_from_lines(["Renter: Alex Example"], page=1),
            page_from_lines(["Witness: Jo Citizen", "Name: Alex Example"], page=2),
        ]
        result = RuleBasedRedactor().redact(pages)
        assert result.pages[1].text == "Witness: [PERSON_2]\nName: [PERSON_1]"

    def test_a_phone_written_two_ways_is_one_number(self) -> None:
        assert norm("PHONE", "+61 412 345 678") == norm("PHONE", "0412 345 678")
        numbering = Placeholders()
        assert numbering.get("PHONE", "+61 412 345 678") == numbering.get("PHONE", "0412345678")


class TestSpans:
    def test_spans_carry_boxes_never_text(self) -> None:
        page = page_from_lines(["Renter: Alex Example"])
        result = RuleBasedRedactor().redact([page])
        (span,) = result.spans
        assert span.kind == "PERSON" and span.placeholder == "[PERSON_1]"
        assert len(span.boxes) == 2  # "Alex", "Example"
        assert "Alex" not in span.model_dump_json()

    def test_the_placeholder_word_covers_the_union_of_the_boxes(self) -> None:
        page = page_from_lines(["Renter: Alex Example"])
        result = RuleBasedRedactor().redact([page])
        alex, example = page.words[1], page.words[2]
        replaced = result.pages[0].words[1]
        assert replaced == Word(
            text="[PERSON_1]", x0=alex.x0, y0=alex.y0, x1=example.x1, y1=example.y1
        )
        assert len(result.pages[0].words) == 2

    def test_the_fixture_lease_redacts_both_parties_and_the_phone(self) -> None:
        result = RuleBasedRedactor().redact(_fixture_pages())
        text = result.pages[0].text
        assert (
            "Sam Sample" not in text and "Alex Example" not in text and "03 9000 0000" not in text
        )
        assert "$2,686.67" in text and "2024-03-01" in text
        assert [s.kind for s in result.spans] == ["PERSON", "PERSON", "PHONE"]
