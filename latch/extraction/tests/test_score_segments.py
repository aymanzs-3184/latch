import json
from pathlib import Path

from latch.config.extraction import ExtractionSettings
from latch.extraction.score_segments import Score, run, score, summary
from latch.extraction.tests.pdfgen import Page, build_pdf


def test_exact_contained_missing():
    gold = ["The renter must not keep pets.", "No smoking inside.", "Rent is due on Mondays."]
    segments = [
        "the renter must NOT keep   pets.",  # case and spacing don't matter
        "No smoking inside. Rent is due on Mondays.",  # two gold clauses merged
    ]
    s = score(gold, segments)
    assert (s.gold, s.exact, s.contained, s.missing) == (3, 1, 2, 0)
    assert (s.segments, s.merged) == (2, 1)


def test_dropped_clause_is_missing():
    assert score(["Garden beds are kept tidy."], ["Something else."]).missing == 1


def test_scores_add_up():
    total = score(["a b"], ["a b"]) + score(["c d"], ["x"])
    assert total == Score(gold=2, exact=1, contained=0, missing=1, segments=2, merged=0)


async def test_run_reads_documents_and_skips_missing_ones(tmp_path: Path):
    lines = ["1. Rent: $620 per week", "2. Bond: $2,480", "Additional terms"]
    lines += ["- The renter must not keep pets.", "- The renter pays for gardening."]
    (tmp_path / "a.pdf").write_bytes(build_pdf([Page(lines)]))
    rows = [
        {"document": "a.pdf", "clauses": [{"text": "The renter must not keep pets."}]},
        {"document": "not-generated.pdf", "clauses": [{"text": "x"}]},
        {"document": "no-terms.pdf", "clauses": []},  # nothing to score: not even looked up
    ]
    gold = tmp_path / "manifest.jsonl"
    gold.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")

    s, skipped = await run(gold, tmp_path, ExtractionSettings(render_dpi=72))
    assert (s.gold, s.exact, skipped) == (1, 1, 1)
    assert "exact       1 (100.0%)" in summary(s, skipped)
