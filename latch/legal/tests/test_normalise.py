"""L3 — normalisation for hashing.

The property that matters: a formatting-only change must not move the hash, or
`section_intervals` fills with rows that represent no change in the law.
"""

from __future__ import annotations

import pytest

from latch.legal.normalise import normalise, text_sha


class TestFormattingDoesNotChangeTheHash:
    @pytest.mark.parametrize(
        ("a", "b"),
        [
            # straight vs curly apostrophe
            ("the renter's bond", "the renter" + chr(0x2019) + "s bond"),
            ('a "bond"', "a " + chr(0x201C) + "bond" + chr(0x201D)),  # straight vs curly quotes
            ("Part 1-Preliminary", "Part 1" + chr(0x2014) + "Preliminary"),  # hyphen vs em dash
            ("1-2 days", "1" + chr(0x2013) + "2 days"),  # hyphen vs en dash
            ("60 days notice", "60" + chr(0x00A0) + "days notice"),  # normal vs non-breaking space
            ("a  b", "a b"),  # collapsed runs of spaces
            ("a\tb", "a b"),  # tab vs space
            ("trailing   ", "trailing"),  # trailing whitespace
            ("a\n\n\nb", "a\nb"),  # collapsed blank lines
            ("text" + chr(0x200B), "text"),  # zero-width space
            ("a\r\nb", "a\nb"),  # CRLF vs LF
        ],
    )
    def test_equivalent_spellings_hash_the_same(self, a, b):
        assert normalise(a) == normalise(b)
        assert text_sha("h", a) == text_sha("h", b)

    def test_a_real_wording_change_does_move_the_hash(self):
        """The guard on the guard: 60 -> 90 days must be a different section."""
        old = "A rental provider must give at least 60 days notice."
        new = "A rental provider must give at least 90 days notice."
        assert text_sha("Rent increases", old) != text_sha("Rent increases", new)

    def test_a_heading_change_moves_the_hash(self):
        body = "(1) Subject to this Act…"
        assert text_sha("What is the maximum bond?", body) != text_sha("Maximum bond", body)


class TestNormalise:
    def test_keeps_line_structure(self):
        """One subsection per line is meaningful; horizontal whitespace is not."""
        assert normalise("(1) first\n(2) second") == "(1) first\n(2) second"

    def test_strips_leading_and_trailing_whitespace(self):
        assert normalise("\n  text  \n") == "text"

    def test_digits_are_never_touched(self):
        assert "2686.67" in normalise("the amount is 2686.67 dollars")
        assert "900" in normalise("the prescribed amount is $900.")

    def test_word_order_is_never_touched(self):
        assert normalise("bond must not exceed") == "bond must not exceed"

    def test_nfkc_folds_compatibility_forms(self):
        assert normalise(chr(0xFB01) + "t") == "fit"  # ligature
        assert normalise(chr(0x2168)) == "IX"  # roman numeral

    def test_removes_footnote_markers(self):
        assert normalise("text" + chr(0x2020)) == "text"
        assert normalise("text" + chr(0x2021) + " more") == "text more"

    def test_empty(self):
        assert normalise("") == ""
        assert normalise("   \n  ") == ""

    def test_is_idempotent(self):
        messy = (
            "  a"
            + chr(0x2019)
            + "s "
            + chr(0x201C)
            + "b"
            + chr(0x201D)
            + " "
            + chr(0x2014)
            + " c\t\td  \n\n\n e  "
        )
        once = normalise(messy)
        assert normalise(once) == once


class TestTextSha:
    def test_is_a_hex_sha256(self):
        sha = text_sha("Maximum bond", "(1) text")
        assert len(sha) == 64
        assert set(sha) <= set("0123456789abcdef")

    def test_is_stable_across_calls(self):
        assert text_sha("h", "b") == text_sha("h", "b")

    def test_heading_and_body_are_not_interchangeable(self):
        """Hashing heading+body naively would make ('ab','') collide with ('a','b')."""
        assert text_sha("ab", "") != text_sha("a", "b")
