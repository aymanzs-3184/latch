"""Zero-shot NLI classifier, hybrid, factory and the comparison script (fake model)."""

import importlib.util
import json
from collections.abc import Sequence
from pathlib import Path
from typing import ClassVar
from uuid import UUID

import pytest

from latch import classifier
from latch.classifier import compare_zero_shot
from latch.classifier.dataset import ClauseRecord
from latch.classifier.keywords import KeywordClassifier
from latch.classifier.nli import HybridClassifier, NliClassifier, Statements
from latch.config import Settings
from latch.config.classifier import ClassifierSettings
from latch.contracts import Clause, ClauseCategory, ClauseLabel, Risk

DOC = UUID(int=1)
SLOTS = Path(classifier.__file__).parent / "data" / "public" / "test-clauses.jsonl"


class FakeScorer:
    """Entailment = 0.9 when the hypothesis contains a word linked to a word in the clause."""

    LINKS: ClassVar[dict[str, str]] = {
        "bond": "bond",
        "inspect": "enter",
        "re-letting": "re-let the property",
    }

    def __init__(self) -> None:
        self.calls = 0

    def entailment(self, pairs: Sequence[tuple[str, str]]) -> list[float]:
        self.calls += 1
        out = []
        for premise, hypothesis in pairs:
            hit = any(
                clause_word in premise.lower() and statement_word in hypothesis.lower()
                for clause_word, statement_word in self.LINKS.items()
            )
            out.append(0.9 if hit else 0.01)
        return out


def _clause(text: str, n: int = 0) -> Clause:
    return Clause(clause_id=f"c{n}", document_id=DOC, ordinal=n, text=text)


def _nli(threshold: float = 0.8) -> NliClassifier:
    return NliClassifier(FakeScorer(), threshold=threshold)


def test_statements_cover_every_category() -> None:
    statements = Statements()
    assert set(statements.category) == set(ClauseCategory)
    assert statements.review


def test_category_is_the_best_statement_and_scores_sum_to_one() -> None:
    [label] = _nli().classify([_clause("The bond will be lodged with the RTBA.")])
    assert label.category is ClauseCategory.BOND
    assert abs(sum(label.category_scores.values()) - 1) < 1e-9
    ClauseLabel.model_validate(label.model_dump())


def test_review_only_at_or_above_the_threshold() -> None:
    clause = _clause("The renter pays all re-letting costs if they leave early.")
    [flagged] = _nli(threshold=0.8).classify([clause])
    [not_flagged] = _nli(threshold=0.95).classify([clause])
    assert (flagged.risk, not_flagged.risk) == (Risk.REVIEW, Risk.OK)
    assert flagged.risk_score == pytest.approx(0.9)


def test_one_model_call_per_batch_and_input_order_kept() -> None:
    nli = _nli()
    clauses = [_clause("Garden beds are kept tidy.", 0), _clause("The bond is $2000.", 1)]
    labels = nli.classify(clauses)
    assert [lb.clause_id for lb in labels] == ["c0", "c1"]
    assert nli.scorer.calls == 1  # type: ignore[attr-defined]  # FakeScorer counts calls


def test_model_id_follows_the_statements_file(tmp_path: Path) -> None:
    changed = tmp_path / "statements.yaml"
    original = Path(classifier.__file__).parent / "nli_statements.yaml"
    changed.write_text(original.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
    other = NliClassifier(FakeScorer(), statements=Statements(changed))
    assert other.model_id != _nli().model_id
    assert _nli().model_id.startswith("nli-nli-deberta-v3-base@")


def test_hybrid_flags_what_either_flags_and_uses_the_keyword_category() -> None:
    # Keywords catch "steam cleaned"; the fake NLI does not.
    clause = _clause("The premises must be professionally steam cleaned before the renter vacates.")
    [nli_label] = _nli().classify([clause])
    [hybrid_label] = HybridClassifier(_nli(), KeywordClassifier()).classify([clause])
    assert nli_label.risk is Risk.OK
    assert hybrid_label.risk is Risk.REVIEW
    # A topic keyword matched ("cleaned"), so hybrid uses the keyword category.
    assert hybrid_label.category is ClauseCategory.FEES
    assert hybrid_label.model_id.startswith("hybrid(")


def test_hybrid_falls_back_to_nli_category_without_topic_words() -> None:
    clause = _clause("Lawns are mown fortnightly.")  # no keyword topic word
    [hybrid_label] = HybridClassifier(_nli(), KeywordClassifier()).classify([clause])
    [nli_label] = _nli().classify([clause])
    assert hybrid_label.category is nli_label.category


@pytest.mark.parametrize("mode", ["nli", "hybrid"])
def test_factory_builds_nli_modes(mode: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(classifier, "CrossEncoderScorer", lambda _model: FakeScorer())
    settings = Settings(classifier=ClassifierSettings(mode=mode, review_threshold=0.7))
    built = classifier.build_classifier(settings)
    assert built.IS_STUB is False  # type: ignore[attr-defined]  # every real class sets it
    inner = built.nli if isinstance(built, HybridClassifier) else built
    assert isinstance(inner, NliClassifier) and inner.threshold == 0.7


# ---- the test-clause file and the comparison ---------------------------------------------


def test_public_file_has_70_confirmed_records_and_sources() -> None:
    """The Fubin-approved snapshot retains unique public text and source references."""
    rows = [json.loads(line) for line in SLOTS.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 70
    assert len({r["id"] for r in rows}) == 70
    assert len({r["text"] for r in rows}) == 70
    for row in rows:
        assert row["source"] == "public" and "Source: " in row["notes"]
        assert row["author"] == "Fubin" and row["human_verified"] is True
    records, pending = compare_zero_shot.load_filled(SLOTS)
    assert len(records) == 70 and pending == 0
    assert compare_zero_shot.load_filled(SLOTS, include_ai_labels=True)[0] == records


def test_ai_labelled_rows_carry_the_caveat() -> None:
    record = ClauseRecord.model_validate_json(
        _row(1, "The bond is $2000.", "bond", "ok", verified=False).replace('"TM"', '"claude"')
    )
    rows = compare_zero_shot.score([record], {"keywords": KeywordClassifier()})
    assert "labelled by Claude" in compare_zero_shot.render([record], rows, pending=0)


def _row(i: int, text: str, category: str, risk: str, *, verified: bool = True) -> str:
    return json.dumps(
        {"id": f"pub-{i:04d}", "text": text, "category": category, "risk": risk,
         "era": "from_2021_03_29", "source": "public", "author": "TM", "notes": "test",
         "human_verified": verified}
    )  # fmt: skip


def test_load_filled_skips_blank_and_unverified(tmp_path: Path) -> None:
    path = tmp_path / "clauses.jsonl"
    blank = json.dumps({"id": "pub-0003", "text": "", "category": "bond", "risk": ""})
    path.write_text(
        "\n".join(
            [
                _row(1, "The bond is $2000.", "bond", "ok"),
                _row(2, "Agent may enter at any time.", "entry", "review", verified=False),
                blank,
            ]
        ),
        encoding="utf-8",
    )
    records, pending = compare_zero_shot.load_filled(path)
    assert [r.id for r in records] == ["pub-0001"] and pending == 1


def test_score_and_render_with_fake_classifiers() -> None:
    records = [
        ClauseRecord.model_validate_json(_row(1, "The bond is $2000.", "bond", "ok")),
        ClauseRecord.model_validate_json(
            _row(2, "Professional cleaning is required.", "fees", "review")
        ),
    ]
    rows = compare_zero_shot.score(records, {"keywords": KeywordClassifier(), "nli": _nli()})
    assert [r["classifier"] for r in rows] == ["keywords", "nli"]
    report = compare_zero_shot.render(records, rows, pending=0)
    assert "Warning" in report and "| keywords |" in report
    assert "No second annotations" in report


@pytest.mark.slow
@pytest.mark.skipif(
    importlib.util.find_spec("sentence_transformers") is None,
    reason="needs sentence-transformers and the cached NLI model",
)
def test_real_model_runs(monkeypatch: pytest.MonkeyPatch) -> None:  # pragma: no cover
    # Cached weights only; tests have no network. The env var alone is not enough when another
    # test imported huggingface_hub / transformers first: both read it once, at import.
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    import huggingface_hub.constants  # noqa: PLC0415
    import transformers.utils.hub  # noqa: PLC0415

    monkeypatch.setattr(huggingface_hub.constants, "HF_HUB_OFFLINE", True)
    monkeypatch.setattr(transformers.utils.hub, "_is_offline_mode", True)
    from latch.classifier.nli import CrossEncoderScorer  # noqa: PLC0415

    nli = NliClassifier(CrossEncoderScorer())
    labels = nli.classify(
        [
            _clause("The agent may enter the premises at any time without notice.", 0),
            _clause("One car space is included with the premises.", 1),
        ]
    )
    assert labels[0].risk is Risk.REVIEW and labels[1].risk is Risk.OK
