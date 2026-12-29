from pathlib import Path

from latch.rules.loader import load_pack
from latch.rules.tests.factories import bond_rule, make_pack, verified_rule, write_rule
from latch.rules.worklist import render

TEST_PACK = Path(__file__).parent / "fixtures" / "pack"


def test_lists_exactly_what_grep_finds():
    """The plan's "done when": grep -r PENDING_LEGAL_REVIEW <pack> matches the worklist."""
    in_files = sum(p.read_text().count("PENDING_LEGAL_REVIEW") for p in TEST_PACK.glob("*.yaml"))
    out = render(load_pack(TEST_PACK, env="test"))
    pending_rows = [line for line in out.splitlines() if line.startswith("| `vic.")]
    pending_rows = [line for line in pending_rows if "`constants." in line or "`citation`" in line]
    assert len(pending_rows) == in_files


def test_pending_row_contents(tmp_path):
    out = render(make_pack(tmp_path, bond_rule(version=1, effective_to="2025-11-25")))
    row = "| `vic.bond.maximum` | 1 | 2021-03-29 to 2025-11-24 |"
    assert f"{row} `constants.rent_threshold` | 900.00 |" in out
    assert f"{row} `citation` | rta1997vic s31 |" in out


def test_verified_pack_has_no_pending_but_still_lists_assumptions(tmp_path):
    write_rule(tmp_path, verified_rule(tmp_path))
    out = render(load_pack(tmp_path, env="test", evidence_root=tmp_path))
    assert "## Pending legal values\n\nNone." in out
    assert "| `weekly_rent` |" in out  # the 52/12 conversion is always an assumption
    assert "| `vic.bond.maximum` | 1 | half_up | CAV method |" in out
