"""Only explicit human answers may change verification or annotation provenance."""

import json
import sys
from typing import Any

import pytest

from latch.classifier.annotate import main, record_answer


def _row() -> dict[str, Any]:
    return dict(
        id="a",
        text="A bond is payable.",
        category="bond",
        risk="ok",
        era="pre_2021",
        source="public",
        author="claude",
        human_verified=False,
        notes="source URL",
    )


def test_human_answer_keeps_provenance_and_second_annotation_independent():
    original = _row()
    reviewed = record_answer(original, "ES", "fees", "review")
    assert not original["human_verified"]
    assert reviewed["text"] == original["text"] and reviewed["notes"] == "source URL"
    assert reviewed["human_verified"] and reviewed["author"] == "ES"
    with pytest.raises(ValueError):
        record_answer(reviewed, "ES", "bond", "ok", secondary=True)
    second = record_answer(reviewed, "TM", "bond", "ok", secondary=True)
    assert second["category"] == "fees" and second["secondary_category"] == "bond"


def test_synthetic_text_stays_synthetic_after_review():
    assert (
        record_answer({**_row(), "source": "synthetic"}, "ES", "bond", "ok")["source"]
        == "synthetic"
    )


def test_ai_author_cannot_claim_human_verification():
    with pytest.raises(ValueError):
        record_answer(_row(), "claude", "bond", "ok")


def test_cli_hides_draft_answers_and_resumes(tmp_path, monkeypatch, capsys):
    source, out = tmp_path / "draft.jsonl", tmp_path / "checked.jsonl"
    source.write_text(json.dumps(_row()) + "\n", "utf-8")
    monkeypatch.setattr(
        sys, "argv", ["annotate", "--input", str(source), "--out", str(out), "--author", "ES"]
    )
    answers = iter(["fees", "review", "yes"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    main()
    assert "claude" not in capsys.readouterr().out
    assert json.loads(out.read_text())["human_verified"]
    main()  # A completed row is not asked or overwritten again.
    assert "Recorded 0" in capsys.readouterr().out
