from dataclasses import dataclass
from uuid import uuid4

from pydantic import TypeAdapter

from latch import extraction
from latch.config import Settings
from latch.config.extraction import ExtractionSettings
from latch.contracts import FIXTURES_DIR, Clause, DocumentRef, PageText, Word
from latch.extraction.segment import FormSegmenter

DOC = DocumentRef(
    document_id=uuid4(), case_id=uuid4(), raw_key="raw/x/y", content_type="application/pdf"
)
GOLDEN = TypeAdapter(list[PageText]).validate_json((FIXTURES_DIR / "pages.json").read_text())


def seg(pages: list[PageText]) -> list[Clause]:
    return FormSegmenter().segment(DOC, pages)


@dataclass(frozen=True)
class L:
    """A line with the layout hints text_layer can give: bold font, source paragraph."""

    text: str
    bold: bool = False
    para: int | None = None


def page(n: int, lines: list[str | L | None], *, top: float = 0.1, pitch: float = 0.03) -> PageText:
    """A text-layer page laid out like text_layer.py does. None = a blank line's worth of gap."""
    words: list[Word] = []
    texts: list[str] = []
    y = top
    for raw in lines:
        if raw is not None:
            line = raw if isinstance(raw, L) else L(raw)
            x = 0.08
            for w in line.text.split():
                words.append(
                    Word(
                        text=w,
                        x0=x,
                        y0=y,
                        x1=x + 0.01 * len(w),
                        y1=y + 0.012,
                        bold=line.bold,
                        paragraph=line.para,
                    )
                )
                x += 0.01 * len(w) + 0.01
            texts.append(" ".join(line.text.split()))
        y += pitch
    return PageText(page=n, source="pdf_text_layer", text="\n".join(texts), words=tuple(words))


# --- the golden sample lease ----------------------------------------------------------


def test_golden_page():
    clauses = seg(GOLDEN)
    assert [(c.item_ref, c.section) for c in clauses] == [
        ("1", "standard"),
        ("2", "standard"),
        ("3", "standard"),
        ("4", "standard"),
        ("5", "standard"),
        ("6", "standard"),
        ("7", "standard"),
        ("additional-1", "additional_terms"),
        ("additional-2", "additional_terms"),
    ]
    assert clauses[4].text == "Rent: $2,686.67 per calendar month, payable in advance"
    assert clauses[7].text == (
        "The renter must pay a $150.00 professional carpet cleaning fee at the end of the tenancy."
    )
    assert [c.clause_id for c in clauses] == [f"c{i:04d}" for i in range(9)]
    assert [c.ordinal for c in clauses] == list(range(9))
    assert all(c.document_id == DOC.document_id and c.page == 1 for c in clauses)


def test_golden_matches_fixture():
    """clauses.json is the redacted segmentation of pages.json: same clauses, ids and boxes."""
    fixture = TypeAdapter(list[Clause]).validate_json((FIXTURES_DIR / "clauses.json").read_text())
    ours = seg(GOLDEN)
    assert [(c.clause_id, c.ordinal, c.item_ref) for c in ours] == [
        (c.clause_id, c.ordinal, c.item_ref) for c in fixture
    ]
    for got, want in zip(ours, fixture, strict=True):
        assert got.section == want.section
        assert got.bbox is not None and want.bbox is not None
        assert abs(got.bbox.y0 - want.bbox.y0) < 1e-3
        assert abs(got.bbox.y1 - want.bbox.y1) < 1e-3
        if "[" not in want.text:  # the redacted ones differ only by the placeholder
            assert got.text == want.text


def test_preamble_is_not_a_clause():
    clauses = seg(GOLDEN)
    assert not any("Form 1" in c.text or "Date of agreement" in c.text for c in clauses)


# --- item headings --------------------------------------------------------------------


def test_heading_number_must_be_next_in_sequence():
    clauses = seg(
        [
            page(
                1,
                [
                    "1. Rent: $620 per week, payable every",
                    "3 months in advance by bank transfer",  # wrapped line, not item 3
                    "2. Bond: $2,480",
                ],
            )
        ]
    )
    assert [c.item_ref for c in clauses] == ["1", "2"]
    assert clauses[0].text == (
        "Rent: $620 per week, payable every 3 months in advance by bank transfer"
    )


def test_item_word_and_paren_forms():
    clauses = seg([page(1, ["Item 1 Date of agreement", "2) Rental provider details"])])
    assert [(c.item_ref, c.text) for c in clauses] == [
        ("1", "Date of agreement"),
        ("2", "Rental provider details"),
    ]


def test_clause_continues_across_pages_and_bbox_stays_on_first_page():
    clauses = seg(
        [
            page(1, ["1. The renter must keep the premises"]),
            page(2, ["reasonably clean.", "2. Bond: $2,480"], top=0.5),
        ]
    )
    first = clauses[0]
    assert first.text == "The renter must keep the premises reasonably clean."
    assert first.page == 1
    assert first.bbox is not None and first.bbox.page == 1 and first.bbox.y1 < 0.2
    assert clauses[1].page == 2


# --- additional terms -----------------------------------------------------------------


def test_additional_terms_bullets_and_letters():
    clauses = seg(
        [
            page(
                1,
                [
                    "1. Rent: $620 per week",
                    "Additional terms (optional)",
                    "- The renter must have the carpets steam cleaned at the end.",
                    "(b) The renter must not hang washing on the balcony at any time.",
                ],
            )
        ]
    )
    assert [c.section for c in clauses] == ["standard", "additional_terms", "additional_terms"]
    assert clauses[2].text == "The renter must not hang washing on the balcony at any time."


def test_numbered_additional_terms_restart_at_one():
    """Terms numbered 1., 2. inside the section are terms, not new Form 1 items."""
    clauses = seg(
        [
            page(
                1,
                [
                    "1. Rent: $620 per week",
                    "2. Bond: $2,480",
                    "Additional terms",
                    "1. The renter must pay for all gardening services monthly.",
                    "2. The renter must not use nails or hooks on any wall.",
                ],
            )
        ]
    )
    assert [c.item_ref for c in clauses] == ["1", "2", "additional-1", "additional-2"]


def test_next_item_ends_additional_terms():
    clauses = seg(
        [
            page(
                1,
                [
                    "1. Rent: $620 per week",
                    "2. Additional terms",
                    "A1. The renter must pay for all gardening services monthly.",
                    "3. Signatures of the renter and the rental provider",
                ],
            )
        ]
    )
    assert [(c.item_ref, c.section) for c in clauses] == [
        ("1", "standard"),
        ("additional-1", "additional_terms"),
        ("3", "standard"),
    ]


def test_unnumbered_additional_terms_split_on_gaps():
    clauses = seg(
        [
            page(
                1,
                [
                    "1. Rent: $620 per week",
                    "Additional terms",
                    "The renter must pay for all gardening services",
                    "on a monthly basis, invoiced by the agent.",
                    None,
                    None,
                    "The renter must not use nails or hooks on any wall.",
                ],
            )
        ]
    )
    assert [c.text for c in clauses[1:]] == [
        "The renter must pay for all gardening services on a monthly basis, invoiced by the agent.",
        "The renter must not use nails or hooks on any wall.",
    ]


def test_short_fragments_merge_into_previous_term():
    clauses = seg(
        [
            page(
                1,
                [
                    "1. Rent: $620 per week",
                    "Additional terms",
                    "- The renter must not keep any animals at the premises.",
                    "- No cats.",
                ],
            )
        ]
    )
    assert len(clauses) == 2
    assert clauses[1].text == ("The renter must not keep any animals at the premises. No cats.")


def test_term_on_the_heading_line_is_kept():
    """S1 in the synthetic-lease evaluation: "Additional Terms: ..." lost its term."""
    clauses = seg(
        [
            page(
                1,
                [
                    "1. Rent: $620 per week",
                    "Additional Terms: The renter must hold contents insurance.",
                    "- The renter must have the carpets professionally cleaned.",
                ],
            )
        ]
    )
    assert [c.text for c in clauses[1:]] == [
        "The renter must hold contents insurance.",
        "The renter must have the carpets professionally cleaned.",
    ]
    assert clauses[1].bbox is not None and clauses[1].bbox.x0 > 0.2  # the term, not the heading


def test_heading_note_is_not_a_term():
    clauses = seg([page(1, ["1. Rent: $620 per week", "Additional terms (optional):"])])
    assert [c.section for c in clauses] == ["standard"]


def test_sub_numbered_terms_and_signature_block():
    """The corpus Form 1 numbers terms 8.1, 8.2 and ends with a signature block."""
    clauses = seg(
        [
            page(
                1,
                [
                    "1. Rental provider details",
                    "2. Renter details",
                    "3. Premises",
                    "4. Additional terms",
                    "4.1 There is no administration charge for paying rent by bank transfer.",
                    "4.2 Leaving early requires payment of all remaining rent in one lump sum.",
                    "Signed by each party:",
                    "Rental provider: [PERSON_1]",
                    "Renter: [PERSON_2]",
                ],
            )
        ]
    )
    assert [c.text for c in clauses if c.section == "additional_terms"] == [
        "There is no administration charge for paying rent by bank transfer.",
        "Leaving early requires payment of all remaining rent in one lump sum.",
    ]


def test_signature_lines_are_furniture():
    """S6: signature lines were glued onto the last term."""
    clauses = seg(
        [
            page(
                1,
                [
                    "1. Rent: $620 per week",
                    "Additional terms",
                    "- The renter must not keep any animals at the premises.",
                    "Tenant Signature: ____________ Date: ________",
                    "Renter 1: /s/ [PERSON_1]",
                ],
            )
        ]
    )
    assert clauses[-1].text == "The renter must not keep any animals at the premises."


def test_blanks_in_a_term_are_not_a_signature():
    clauses = seg(
        [page(1, ["1. Rent: $620 per week", "Additional terms", "- The renter pays $____ a week."])]
    )
    assert clauses[-1].text == "The renter pays $____ a week."


# --- bold headings --------------------------------------------------------------------


def test_bold_heading_joins_its_clause():
    """S5: a heading on its own line became a clause of its own (52 duplicate flags)."""
    clauses = seg(
        [
            page(
                1,
                [
                    "1. Rent: $620 per week",
                    "Additional terms",
                    L("SC1 Security arrangements", bold=True),
                    None,
                    None,
                    "The renter must pay an extra $500 key bond.",
                    L("SC2 Funds before key collection", bold=True),
                    "All rent for the term must be paid before the keys are collected.",
                ],
            )
        ]
    )
    assert [c.text for c in clauses[1:]] == [
        "SC1 Security arrangements The renter must pay an extra $500 key bond.",
        "SC2 Funds before key collection All rent for the term must be paid before the keys"
        " are collected.",
    ]


def test_heading_without_bold_still_joins_the_clause_after_it():
    """Photos and OCR have no font: a clause code or Title Case line is a heading too."""
    clauses = seg(
        [
            page(
                1,
                [
                    "1. Rent: $620 per week",
                    "Additional terms",
                    "C1 Items and Starting Record",
                    None,
                    None,
                    "The renter accepts the inventory as complete.",
                ],
            )
        ]
    )
    assert [c.text for c in clauses[1:]] == [
        "C1 Items and Starting Record The renter accepts the inventory as complete."
    ]


def test_bold_title_is_not_the_heading_of_the_particulars():
    clauses = seg(
        [
            page(
                1,
                [
                    L("RESIDENTIAL TENANCY AGREEMENT", bold=True, para=1),
                    L("Premises: [ADDRESS_1]", para=2),
                    L("Bond: $3,100", para=3),
                ],
            )
        ]
    )
    assert [c.text for c in clauses] == [
        "RESIDENTIAL TENANCY AGREEMENT",
        "Premises: [ADDRESS_1]",
        "Bond: $3,100",
    ]


def test_all_bold_text_is_not_all_headings():
    clauses = seg(
        [
            page(
                1,
                [
                    "1. Rent: $620 per week",
                    "Additional terms",
                    L("The renter must not keep any animals", bold=True),
                    L("at the premises.", bold=True),
                    None,
                    None,
                    L("The renter must not smoke anywhere at the premises.", bold=True),
                ],
            )
        ]
    )
    assert len(clauses) == 3


# --- leases that aren't a Form 1 ------------------------------------------------------


def test_generic_numbered_list_is_terms_not_form_items():
    """S2/S3: "Terms: 1. ... 2. ..." was read as Form 1 items and the particulars above
    it were thrown away as preamble."""
    clauses = seg(
        [
            page(
                1,
                [
                    "RESIDENTIAL LEASE",
                    None,
                    None,
                    "Bond: $1,600 plus a $600 non-returnable pet deposit",
                    "Terms:",
                    "1. The landlord may change the locks if rent is late.",
                    "2. The tenant may not have guests after midnight.",
                ],
            )
        ]
    )
    assert all(c.section == "unknown" and c.item_ref is None for c in clauses)
    texts = [c.text for c in clauses]
    assert "Bond: $1,600 plus a $600 non-returnable pet deposit" in texts
    assert texts[-2:] == [
        "Terms: The landlord may change the locks if rent is late.",
        "The tenant may not have guests after midnight.",
    ]


def test_particulars_lines_are_one_clause_each():
    """S4: single-spaced "Label: value" lines in a converted .docx were one block."""
    clauses = seg(
        [
            page(
                1,
                [
                    "Premises: [ADDRESS_1]",
                    "Term: 12 months from 1 March 2026",
                    "Rent: $600 per week, six weeks payable in advance",
                    "Bond: $2,400",
                ],
            )
        ]
    )
    assert [c.text for c in clauses] == [
        "Premises: [ADDRESS_1]",
        "Term: 12 months from 1 March 2026",
        "Rent: $600 per week, six weeks payable in advance",
        "Bond: $2,400",
    ]


def test_numbered_terms_after_the_heading_dont_make_a_form_1():
    """Found on a real converted .docx: "1. ... 2. Rent may be increased ..." under
    Additional Terms made it a "Form 1", and the particulars above were dropped."""
    clauses = seg(
        [
            page(
                1,
                [
                    "Bond: $3,100",
                    "Additional Terms:",
                    "1. The landlord may enter the premises at any time without notice.",
                    "2. Rent may be increased every six months with 30 days' notice.",
                ],
            )
        ]
    )
    assert [c.section for c in clauses] == ["unknown", "additional_terms", "additional_terms"]


def test_text_before_additional_terms_is_kept_outside_a_form_1():
    """S2: in a Word lease the particulars above "Additional Terms" were dropped."""
    clauses = seg(
        [
            page(
                1,
                [
                    "Rent: $600 per week, six weeks payable upfront",
                    "Additional Terms: Contents insurance is compulsory.",
                ],
            )
        ]
    )
    assert [(c.section, c.text) for c in clauses] == [
        ("unknown", "Rent: $600 per week, six weeks payable upfront"),
        ("additional_terms", "Contents insurance is compulsory."),
    ]


# --- source paragraphs (tagged PDF) ---------------------------------------------------


def test_source_paragraphs_split_single_spaced_text():
    clauses = seg(
        [
            page(
                1,
                [
                    L("This agreement is made between the parties below.", para=1),
                    L("The tenant must pay all of the landlord's legal costs", para=2),
                    L("for any matter, whether or not the tenant is at fault.", para=2),
                    L("The tenant must use the landlord's agent in future.", para=3),
                ],
            )
        ]
    )
    assert [c.text for c in clauses] == [
        "This agreement is made between the parties below.",
        "The tenant must pay all of the landlord's legal costs for any matter, whether or"
        " not the tenant is at fault.",
        "The tenant must use the landlord's agent in future.",
    ]


def test_source_paragraph_wins_over_a_wide_gap():
    clauses = seg(
        [
            page(
                1,
                [
                    L("The tenant must pay a cleaning fee when they leave", para=7),
                    None,
                    None,
                    L("of $400, whatever the condition of the premises.", para=7),
                ],
            )
        ]
    )
    assert len(clauses) == 1


def test_wrapped_table_cell_stays_one_clause():
    """Found on external lease T02: a Word table row "Term | 6-month ... 10-" wraps, and
    the wrapped line holds only the value cell. Comparing first words split the value in
    two (and lost the 10-year renewal issue) and glued the next row onto it."""
    p = page(
        1,
        [
            L("Term 6-month fixed term; automatically converts to a 10-", para=2),
            L("year further term unless Tenant gives 180 days' notice.", para=2),
            L("Rent $620 per week", para=4),
        ],
    )
    label_cells = {0: 1, 18: 3}  # "Term" and "Rent" sit in their own (label) cells
    words = tuple(
        w.model_copy(update={"paragraph": label_cells[i]}) if i in label_cells else w
        for i, w in enumerate(p.words)
    )
    assert words[0].text == "Term" and words[18].text == "Rent"
    clauses = seg([p.model_copy(update={"words": words})])
    assert [c.text for c in clauses] == [
        "Term 6-month fixed term; automatically converts to a 10- year further term unless"
        " Tenant gives 180 days' notice.",
        "Rent $620 per week",
    ]


def test_source_paragraph_continues_across_pages():
    clauses = seg(
        [
            page(1, [L("The tenant must keep the premises", para=4)]),
            page(2, [L("reasonably clean.", para=4), L("Pets are not allowed inside.", para=5)]),
        ]
    )
    assert [c.text for c in clauses] == [
        "The tenant must keep the premises reasonably clean.",
        "Pets are not allowed inside.",
    ]


# --- furniture, fallback, edges -------------------------------------------------------


def test_repeated_header_and_footer_dropped():
    pages = [
        page(n, ["Residential Rental Agreement", body, f"Page {n} of 3"])
        for n, body in [
            (1, "1. Rent: $620 per week"),
            (2, "2. Bond: $2,480"),
            (3, "3. Urgent repairs: call the agent"),
        ]
    ]
    clauses = seg(pages)
    assert [c.text for c in clauses] == [
        "Rent: $620 per week",
        "Bond: $2,480",
        "Urgent repairs: call the agent",
    ]


def test_page_number_dropped_even_on_one_page():
    """A photo is one page, so repetition can't spot the footer; the pattern can."""
    clauses = seg([page(1, ["1. Rent: $620 per week", "2. Bond: $2,480", "Page 1 of 3"])])
    assert [c.text for c in clauses] == ["Rent: $620 per week", "Bond: $2,480"]


def test_no_headings_falls_back_to_paragraphs():
    clauses = seg(
        [
            page(
                1,
                [
                    "This lease is between the owner and the tenant named below.",
                    "It runs for twelve months from the start date.",
                    None,
                    None,
                    "The tenant must pay a cleaning fee when they leave.",
                ],
            )
        ]
    )
    assert [c.section for c in clauses] == ["unknown", "unknown"]
    assert all(c.item_ref is None for c in clauses)
    assert clauses[1].text == "The tenant must pay a cleaning fee when they leave."


def test_no_pages_no_clauses():
    assert seg([]) == []


def test_text_without_word_boxes_still_segments():
    p = PageText(page=1, source="ocr", text="1. Rent: $620 per week\n2. Bond: $2,480")
    clauses = seg([p])
    assert [c.item_ref for c in clauses] == ["1", "2"]
    assert all(c.bbox is None for c in clauses)


def test_deterministic():
    assert seg(GOLDEN) == seg(GOLDEN)


# --- factory --------------------------------------------------------------------------


def test_factory_real_outside_stub_mode():
    s = Settings(extraction=ExtractionSettings(mode="replay"))
    assert isinstance(extraction.build_segmenter(s), FormSegmenter)
    assert not getattr(FormSegmenter, "IS_STUB", False)
