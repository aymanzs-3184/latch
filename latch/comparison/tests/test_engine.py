import numpy as np
import pytest

from latch.comparison.engine import canonical, compare_sections, text_diff
from latch.comparison.schema import Section


def sections(*texts: str) -> list[Section]:
    return [Section(text=t, page=1, ordinal=i) for i, t in enumerate(texts)]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("Bond $3,000.00", "Bond $2,600.00"),
        ("Must pay by 01/03/2026.", "Must pay by 01/04/2026."),
        ("The renter must allow entry.", "The renter must not allow entry."),
        ("The owner may enter.", "The owner must enter."),
        ("Costs — payable!\nNew line.", "Costs — not payable?\nNew line."),
        ("", "A new clause."),
        ("A removed clause.", ""),
    ],
)
def test_diffs_preserve_every_character_and_show_small_edits(old, new):
    left, right = text_diff(old, new)
    assert "".join(s.text for s in left) == old
    assert "".join(s.text for s in right) == new
    assert any(s.kind != "equal" for s in (*left, *right))


def test_case_dates_and_negation_are_not_normalised_away():
    assert canonical("Must NOT pay $3000.") != canonical("Must pay $3000.")
    assert canonical("01/02/2026") != canonical("02/01/2026")
    assert canonical("Rent   $500\nweekly") == canonical("Rent $500 weekly")


def test_reordered_exact_matches_and_duplicate_clauses_are_preserved():
    old = sections("Rent $500 weekly.", "Bond $2000.", "Rent $500 weekly.")
    new = sections("Bond $2000.", "Rent $500 weekly.", "Rent $500 weekly.")
    changes = compare_sections(old, new, np.eye(3, dtype=np.float32))
    assert [c.kind for c in changes] == ["unchanged"] * 3
    assert len({c.old.ordinal for c in changes if c.old is not None}) == 3
    assert sum(c.moved for c in changes) == 2


def test_semantic_pair_can_find_a_reworded_clause_after_reordering():
    old = sections("Animals need approval.", "Rent is $500 per week.")
    new = sections("Rent is $550 per week.", "Permission is required before keeping a pet.")
    scores = np.asarray([[0.10, 0.92], [0.95, 0.12]], dtype=np.float32)
    changes = compare_sections(old, new, scores)
    assert [c.kind for c in changes] == ["modified", "modified"]
    assert [c.old.ordinal for c in changes if c.old is not None] == [1, 0]
    assert all(c.moved for c in changes)


def test_unrelated_clauses_remain_additions_and_removals():
    changes = compare_sections(
        sections("Rent is due each week."),
        sections("No guests may stay overnight."),
        np.asarray([[0.1]], dtype=np.float32),
    )
    assert [c.kind for c in changes] == ["added", "removed"]


def test_ambiguous_semantic_matches_are_not_forced():
    changes = compare_sections(
        sections("Approval is required."),
        sections("Permission for pets.", "Permission for visitors."),
        np.asarray([[0.88, 0.88]], dtype=np.float32),
    )
    assert [c.kind for c in changes] == ["added", "added", "removed"]


def test_adding_a_clause_does_not_mark_every_other_clause_as_moved():
    old = sections("Rent $500.", "Bond $2000.")
    new = sections("New unrelated statement.", "Rent $500.", "Bond $2000.")
    changes = compare_sections(old, new, np.zeros((2, 3), dtype=np.float32))
    assert not any(c.moved for c in changes)


@pytest.mark.parametrize("matrix", [np.zeros((2, 1)), np.asarray([[float("nan")]])])
def test_invalid_matrix_is_rejected(matrix):
    with pytest.raises(ValueError, match="invalid_similarity_matrix"):
        compare_sections(sections("Old"), sections("New"), matrix)
