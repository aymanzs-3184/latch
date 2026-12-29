from typing import Any
from uuid import uuid4

import pytest
from pydantic import TypeAdapter

from latch.config.extraction import ExtractionSettings
from latch.contracts import FIXTURES_DIR, DocumentRef, FieldName, LeaseExtraction, PageText
from latch.contracts.ports import Extractor
from latch.extraction.errors import NotALease, VlmUnavailable
from latch.extraction.extractor import VlmExtractor

PAGES = TypeAdapter(list[PageText]).validate_json((FIXTURES_DIR / "pages.json").read_text())
DOC = DocumentRef(
    document_id=uuid4(),
    case_id=uuid4(),
    raw_key="raw/x",
    content_type="application/pdf",
    sha256="d" * 64,
)
S = ExtractionSettings(samples=3, prompt_version="extract_v1")  # the six core fields only
S2 = ExtractionSettings(samples=3, prompt_version="extract_v2")


def sample(**over) -> dict[str, Any]:
    """What the model returns for the golden lease (pages.json), with overrides."""
    base = {
        "is_residential_rental_agreement": True,
        "rent_amount": {"as_printed": "$2,686.67", "page": 1},
        "rent_period": "calendar_month",
        "bond_amount": {"as_printed": "$3,500.00", "page": 1},
        "agreement_date": {"as_printed": "2024-03-01", "page": 1},
        "start_date": {"as_printed": "2024-03-15", "page": 1},
        "end_date": {"as_printed": "2025-03-14", "page": 1},
    }
    return base | over


class Scripted:
    """Fake VLMClient returning scripted samples by sample_index."""

    model_id = "fake-vlm@test"

    def __init__(self, *responses: dict[str, Any]):
        self.responses = responses
        self.calls: list[dict[str, Any]] = []

    async def complete_json(self, **kw):
        self.calls.append(kw)
        return self.responses[kw["sample_index"]]


async def _run(*responses: dict[str, Any], pages=PAGES, s=S) -> tuple[LeaseExtraction, Scripted]:
    client = Scripted(*responses)
    x = await VlmExtractor(client, s).extract(DOC, [b"png"] * len(pages), pages)
    return x, client


async def test_unanimous_and_found_is_full_confidence():
    x, _ = await _run(sample(), sample(), sample())
    assert x.below(0.85) == []
    rent = x.fields[FieldName.RENT_AMOUNT]
    assert (rent.value, rent.confidence, rent.agreement, rent.found_in_text) == (
        "2686.67", 1.0, 1.0, True,
    )  # fmt: skip
    assert rent.bbox is not None and rent.bbox.page == 1
    assert x.fields[FieldName.RENT_PERIOD].found_in_text is None
    assert x.model_id == "fake-vlm@test"
    assert x.prompt_version == "extract_v1"


async def test_two_of_three_is_gated():
    other = sample(bond_amount={"as_printed": "$3,600.00", "page": 1})
    x, _ = await _run(sample(), sample(), other)
    bond = x.fields[FieldName.BOND_AMOUNT]
    assert (bond.value, bond.confidence) == ("3500.00", 0.66)
    assert bond.samples == ("3500.00", "3500.00", "3600.00")
    assert x.below(0.85) == [FieldName.BOND_AMOUNT]


async def test_unanimous_but_not_printed_is_capped():
    """The model converted monthly rent to weekly: agreed, but that number isn't printed."""
    weekly = sample(rent_amount={"as_printed": "$620.00", "page": 1})
    x, _ = await _run(weekly, weekly, weekly)
    rent = x.fields[FieldName.RENT_AMOUNT]
    assert (rent.value, rent.agreement, rent.found_in_text, rent.confidence) == (
        "620.00", 1.0, False, 0.5,
    )  # fmt: skip
    assert rent.bbox is None
    assert FieldName.RENT_AMOUNT in x.below(0.85)


async def test_absent_field_unanimous_none():
    periodic = sample(end_date={"as_printed": None, "page": None})
    x, _ = await _run(periodic, periodic, periodic)
    end = x.fields[FieldName.END_DATE]
    assert (end.value, end.confidence, end.found_in_text) == (None, 1.0, None)


async def test_not_a_lease():
    no = sample(is_residential_rental_agreement=False)
    with pytest.raises(NotALease):
        await _run(no, no, sample())


async def test_invalid_sample_lowers_agreement_but_does_not_crash():
    x, _ = await _run(sample(), {"garbage": True}, sample())
    rent = x.fields[FieldName.RENT_AMOUNT]
    assert rent.samples == ("2686.67", None, "2686.67")
    assert rent.confidence == 0.66


async def test_invalid_samples_do_not_vote_not_a_lease():
    x, _ = await _run({}, {}, sample())
    assert x.fields[FieldName.RENT_AMOUNT].confidence == 0.0


async def test_all_samples_invalid_is_transient():
    with pytest.raises(VlmUnavailable):
        await _run({}, {}, {})


async def test_unparseable_printed_value_votes_none():
    odd = sample(rent_amount={"as_printed": "$600-$650", "page": 1})
    x, _ = await _run(odd, odd, odd)
    assert x.fields[FieldName.RENT_AMOUNT].value is None


async def test_text_layer_sent_only_for_pdf_text_pages():
    scanned = PAGES[0].model_copy(update={"page": 2, "source": "ocr", "text": "OCR TEXT"})
    _, client = await _run(sample(), sample(), sample(), pages=[PAGES[0], scanned])
    kw = client.calls[0]
    assert kw["page_texts"] == [PAGES[0].text, None]
    assert kw["document_sha256"] == DOC.sha256
    assert [c["sample_index"] for c in client.calls] == [0, 1, 2]


async def test_pages_capped_at_max_pages_to_model():
    many = [PAGES[0].model_copy(update={"page": i}) for i in range(1, 9)]
    _, client = await _run(sample(), sample(), sample(), pages=many,
                           s=S.model_copy(update={"max_pages_to_model": 6}))  # fmt: skip
    assert len(client.calls[0]["images_png"]) == 6
    assert len(client.calls[0]["page_texts"]) == 6


def test_satisfies_port():
    ex = VlmExtractor(Scripted(), S)
    assert isinstance(ex, Extractor)
    assert not getattr(ex, "IS_STUB", False)


# --- extract_v2: lease facts ----------------------------------------------------------

NONE = {"as_printed": None, "page": None}


def sample_v2(**over) -> dict[str, Any]:
    """A v2 answer for the golden lease: the core fields, and no lease facts stated."""
    base = sample() | {
        "other_security_amounts": [],
        "advance_rent": NONE,
        "bond_paid_date": NONE,
        "bond_lodged_date": NONE,
        "bond_lodgement": "not_stated",
        "notice_date": NONE,
        "increase_effective_date": NONE,
        "increase_interval": NONE,
        "increase_notice": NONE,
    }
    return base | over


async def test_v1_prompt_reads_lease_facts_as_confidently_absent():
    x, _ = await _run(sample(), sample(), sample())
    for name in (FieldName.OTHER_SECURITY_AMOUNT, FieldName.INCREASE_INTERVAL):
        f = x.fields[name]
        assert (f.value, f.confidence) == (None, 1.0)
    assert x.below(0.85) == []


async def test_v2_unstated_lease_facts_are_absent_and_pass_the_gate():
    x, client = await _run(sample_v2(), sample_v2(), sample_v2(), s=S2)
    assert x.prompt_version == "extract_v2"
    assert "other_security_amounts" in client.calls[0]["schema"]["properties"]
    assert x.below(0.85) == []
    assert "bond_lodgement" not in x.facts(0.85)


async def test_v2_lease_facts_are_canonical():
    one = sample_v2(
        advance_rent={"as_printed": "first 6 weeks", "page": 1},
        bond_lodgement="not_lodged",
        increase_interval={"as_printed": "every six months", "page": 1},
        increase_notice={"as_printed": "30 days’ written notice", "page": 1},  # noqa: RUF001 — leases print a curly apostrophe
    )
    x, _ = await _run(one, one, one, s=S2)
    facts = x.facts(0.85)
    assert facts["advance_rent_period"] == "6 weeks"
    assert "advance_rent_amount" not in facts
    assert facts["bond_lodgement"] == "not_lodged"
    assert (facts["increase_interval"], facts["increase_notice"]) == ("6 months", "30 days")
    # Durations and enums have nothing to look up in the text layer.
    assert x.fields[FieldName.INCREASE_NOTICE].found_in_text is None


async def test_v2_advance_rent_amount_wins_over_its_period():
    one = sample_v2(advance_rent={"as_printed": "eight weeks of rent, $2,480", "page": 1})
    x, _ = await _run(one, one, one, s=S2)
    assert x.fields[FieldName.ADVANCE_RENT_AMOUNT].value == "2480.00"
    assert x.fields[FieldName.ADVANCE_RENT_PERIOD].value is None


async def test_v2_other_security_is_summed_and_each_part_located():
    # pages.json prints $3,500.00 (the bond) and $2,686.67 (the rent); use those as "deposits".
    one = sample_v2(
        other_security_amounts=[
            {"as_printed": "$3,500.00", "page": 1},
            {"as_printed": "$2,686.67", "page": 1},
        ]
    )
    x, _ = await _run(one, one, one, s=S2)
    f = x.fields[FieldName.OTHER_SECURITY_AMOUNT]
    assert (f.value, f.found_in_text, f.confidence) == ("6186.67", True, 1.0)
    assert f.bbox is not None


async def test_v2_other_security_not_printed_is_capped():
    one = sample_v2(other_security_amounts=[{"as_printed": "$611.00", "page": 1}])
    x, _ = await _run(one, one, one, s=S2)
    f = x.fields[FieldName.OTHER_SECURITY_AMOUNT]
    assert (f.value, f.found_in_text) == ("611.00", False)
    assert FieldName.OTHER_SECURITY_AMOUNT in x.below(0.85)


async def test_v2_unreadable_deposit_spoils_the_total():
    one = sample_v2(other_security_amounts=[{"as_printed": "$600", "page": 1}, NONE])
    x, _ = await _run(one, one, one, s=S2)
    assert x.fields[FieldName.OTHER_SECURITY_AMOUNT].value is None


async def test_v1_shaped_answer_to_v2_prompt_is_invalid():
    with pytest.raises(VlmUnavailable):
        await _run(sample(), sample(), sample(), s=S2)
