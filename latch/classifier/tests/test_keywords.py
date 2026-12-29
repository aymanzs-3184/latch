"""Keyword tagger: contract, the labels.yaml examples, and the prod wiring."""

from pathlib import Path
from uuid import UUID

import pytest
import yaml
from pydantic import TypeAdapter

from latch import classifier
from latch.classifier.keywords import KeywordClassifier
from latch.config import Settings
from latch.config.classifier import ClassifierSettings
from latch.contracts import FIXTURES_DIR, Clause, ClauseCategory, ClauseLabel, Risk

LABELS_YAML = Path(classifier.__file__).parent / "labels.yaml"
DOC = UUID(int=1)


def _clause(text: str, n: int = 0) -> Clause:
    return Clause(clause_id=f"c{n}", document_id=DOC, ordinal=n, text=text)


def _label(text: str) -> ClauseLabel:
    [label] = KeywordClassifier().classify([_clause(text)])
    return label


def _examples() -> list[tuple[str, ClauseCategory, Risk]]:
    """The 14 AI-written illustrations in labels.yaml (a smoke test, not an accuracy claim)."""
    data = yaml.safe_load(LABELS_YAML.read_text(encoding="utf-8"))["examples"]
    out = []
    for category in ClauseCategory:
        for risk in Risk:
            out.append((data[category.value][risk.value], category, risk))
    return out


@pytest.mark.parametrize(("text", "category", "risk"), _examples())
def test_labels_yaml_examples(text: str, category: ClauseCategory, risk: Risk) -> None:
    label = _label(text)
    assert (label.category, label.risk) == (category, risk)


@pytest.mark.parametrize(
    ("text", "category", "risk"),
    [
        (
            "The renter must pay $150 for professional carpet cleaning at the end of the tenancy.",
            ClauseCategory.FEES,
            Risk.REVIEW,
        ),
        ("The agent may inspect the premises without notice.", ClauseCategory.ENTRY, Risk.REVIEW),
        (
            "Entry for a routine inspection requires 7 days written notice.",
            ClauseCategory.ENTRY,
            Risk.OK,
        ),
        ("A lease break fee of $500 applies.", ClauseCategory.BREAK_LEASE, Risk.REVIEW),
        ("The bond will be lodged with the RTBA.", ClauseCategory.BOND, Risk.OK),
        ("No smoking inside the premises.", ClauseCategory.OTHER, Risk.OK),
    ],
)
def test_common_clauses(text: str, category: ClauseCategory, risk: Risk) -> None:
    label = _label(text)
    assert (label.category, label.risk) == (category, risk)


def test_a_no_fee_statement_is_not_flagged() -> None:
    assert _label("There is no key fee or administration charge.").risk is Risk.OK


def test_labels_follow_the_contract_and_input_order() -> None:
    raw = (FIXTURES_DIR / "clauses.json").read_text(encoding="utf-8")
    clauses = TypeAdapter(list[Clause]).validate_json(raw)
    labels = KeywordClassifier().classify(clauses)
    assert [lb.clause_id for lb in labels] == [c.clause_id for c in clauses]
    for lb in labels:
        ClauseLabel.model_validate(lb.model_dump())
        assert abs(sum(lb.category_scores.values()) - 1.0) < 1e-6
        assert lb.model_id.startswith("keywords-v2@")


def test_deterministic() -> None:
    clauses = [_clause(text, n) for n, (text, _, _) in enumerate(_examples())]
    assert KeywordClassifier().classify(clauses) == KeywordClassifier().classify(clauses)


def test_factory_builds_it_and_it_is_not_a_stub_so_prod_can_start() -> None:
    settings = Settings(classifier=ClassifierSettings(mode="keywords"))
    built = classifier.build_classifier(settings)
    assert isinstance(built, KeywordClassifier)
    assert built.IS_STUB is False


def test_model_id_starts_with_keywords_so_the_report_can_say_reduced_mode() -> None:
    # latch/report/compose.py KEYWORD_MODEL_ID_PREFIX relies on this.
    assert KeywordClassifier().model_id.startswith("keywords")


@pytest.mark.parametrize(
    "text",
    [
        # Added 2026-10-21 from the external synthetic leases (evaluation fix 4).
        "Tenant irrevocably waives right to apply to VCAT; all disputes decided by the Landlord.",
        "Any dispute must be resolved by private arbitration.",
        "Governing Law - Lease governed by laws of Delaware, USA.",
        "Bond $1,600 plus $600 non-returnable pet deposit.",
        "Bond will not be lodged with the Residential Tenancies Bond Authority.",
        "Landlord may change locks after three days' unpaid rent without court order.",
        "Landlord may operate CCTV inside bedrooms.",
        "Late Rent - 15 % of outstanding rent per day.",
        "Late Fees - $30 per day commencing one day after due date.",
        "Rent must be paid by post-dated cheques for the entire term.",
        "Rent payable monthly in advance (first 6 weeks required upfront).",
        "Rent may be increased every 6 months with only 30 days' written notice.",
        "Landlord may increase rent every 30 days with 5 days" + chr(0x2019) + " written notice.",
        "The renter must buy and maintain an insurance policy covering the furniture.",
        "Additional Term: No pets of any kind permitted under any circumstances.",
        "Renter pays for all water usage even if premises not separately metered.",
    ],
)
def test_terms_from_the_external_leases_are_review(text: str) -> None:
    assert _label(text).risk is Risk.REVIEW


@pytest.mark.parametrize(
    "text",
    [
        # A condition note, not a term (L017/L018): no cleaning is asked for or charged.
        "Entry photographs show faded carpet. No professional carpet cleaning occurred before "
        "the tenancy.",
        "A pet request will be considered using the applicable process. "
        "There is no extra pet bond.",
        "Governing law: this agreement is governed by the law of Victoria.",
        "The rent will be reviewed every 12 months with 60 days' written notice.",
        "The tenant may make a structural change only if the lessor agrees.",
    ],
)
def test_lookalike_terms_stay_ok(text: str) -> None:
    assert _label(text).risk is Risk.OK


def test_a_required_professional_clean_is_still_review() -> None:
    text = "The renter must have the carpets professionally steam cleaned when they leave."
    assert _label(text).risk is Risk.REVIEW
