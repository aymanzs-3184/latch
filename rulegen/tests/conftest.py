"""Shared fixtures for the rulegen tests.

Most tests run against a **synthetic** corpus built in-test: three tiny instruments with
exactly the features the stages have to handle (a renumbering, a prescribed-amount reference, a
parallel rooming-house Part, a revoked predecessor). That keeps the unit tests fast and makes
each behaviour visible in the fixture rather than buried in 49,744 real sections.

`real_corpus` is the actual corpus. It is marked `slow` wherever it is used, and skips when the
DOCX files are not on disk, so the suite still runs on a fresh checkout.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from latch.legal.versions import VersionMeta
from rulegen.corpus import Corpus, Section
from rulegen.discover import ParamSpec, RuleTargetSpec, Seed

ROOT = Path(__file__).resolve().parents[2]


def meta(
    act_id: str, label: str, effective_from: str, effective_to: str | None = None
) -> VersionMeta:
    return VersionMeta(
        act_id=act_id,
        version_label=label,
        effective_from=date.fromisoformat(effective_from),
        effective_to=date.fromisoformat(effective_to) if effective_to else None,
        source_url=f"https://example.invalid/{act_id}/{label}",
        document_url=f"https://example.invalid/{act_id}/{label}.docx",
        sha256="0" * 64,
        retrieved_at=datetime(2026, 10, 2, tzinfo=UTC),
        filename=f"{act_id}/v{label}.docx",
    )


class FakeCorpus(Corpus):
    """A Corpus whose sections come from a dict instead of from DOCX files on disk."""

    def __init__(
        self,
        index: list[VersionMeta],
        sections: dict[tuple[str, str], list[Section]],
        cessations: dict[str, object] | None = None,
    ) -> None:
        super().__init__(
            index,
            raw_dir=Path("/nonexistent"),
            cache_dir=Path("/nonexistent"),
            cessations=cessations,  # type: ignore[arg-type]  # {act_id: date}
        )
        self._fake = sections

    def sections(self, act_id: str, version_label: str) -> Mapping[str, Section]:
        return {s.section_id: s for s in self._fake.get((act_id, version_label), [])}


def section(
    act_id: str,
    label: str,
    section_id: str,
    heading: str,
    body: str,
    *,
    part: str = "Part 2-Residential rental agreements",
    division: str = "",
) -> Section:
    return Section(
        act_id=act_id,
        version_label=label,
        section_id=section_id,
        heading=heading,
        body=body,
        part=part,
        division=division,
    )


# The synthetic Act: s 31 states its own threshold in v001, then defers to the Regulations in
# v002 (which is the real 2021 reform in miniature). s 90 is the rooming-house parallel.
ACT = "act1997"
REG_OLD = "reg2008"
REG_NEW = "reg2021"


@pytest.fixture
def corpus() -> FakeCorpus:
    return build_corpus()


def build_corpus(extra: dict[tuple[str, str], list[Section]] | None = None) -> FakeCorpus:
    """The synthetic corpus, with `extra` sections appended to the versions they name."""
    index = [
        meta(ACT, "001", "2011-01-01", "2021-03-29"),
        meta(ACT, "002", "2021-03-29"),
        meta(REG_OLD, "001", "2011-01-01"),
        meta(REG_NEW, "001", "2021-03-29"),
    ]
    sections = {
        (ACT, "001"): [
            section(
                ACT,
                "001",
                "31",
                "What is the maximum bond?",
                "(1) A person must not accept a bond the total of which exceeds the amount of "
                "rent payable for one month, unless an order is in force under section 33.\n"
                "(3) Subsection (1) does not apply if the rent payable for 1 week exceeds $350.",
            ),
            section(
                ACT,
                "001",
                "33",
                "Application to increase the maximum bond",
                "The Tribunal may make an order under section 31.",
            ),
            section(
                ACT,
                "001",
                "90",
                "Maximum bond for a rooming house",
                "A rooming house owner must not accept a bond exceeding 14 days rent.",
                part="Part 3-Rooming houses",
            ),
        ],
        (ACT, "002"): [
            section(
                ACT,
                "002",
                "31",
                "What is the maximum bond?",
                "(1) A person must not accept a bond the total of which exceeds the amount of "
                "rent payable for one month, unless an order is in force under section 33.\n"
                "(3) Subsection (1) does not apply if the weekly rent exceeds the "
                "prescribed amount.",
            ),
            section(
                ACT,
                "002",
                "33",
                "Application to increase the maximum bond",
                "The Tribunal may make an order under section 31.",
            ),
        ],
        (REG_OLD, "001"): [
            section(
                REG_OLD,
                "001",
                "4",
                "Revocations",
                "The Residential Tenancies Regulations 1998 are revoked.",
                part="",
            ),
        ],
        (REG_NEW, "001"): [
            section(
                REG_NEW,
                "001",
                "17",
                "Amount of rent for which maximum bond does not apply",
                "For the purposes of section 31(3) of the Act, the prescribed amount is $900.",
                part="",
            ),
            section(
                REG_NEW,
                "001",
                "78",
                "Amount of rent for which maximum bond does not apply",
                "For the purposes of section 206K(2) of the Act, the prescribed amount is $900.",
                part="",
            ),
            section(
                REG_NEW,
                "001",
                "4",
                "Revocation",
                "The Residential Tenancies Regulations 2008 are revoked.",
                part="",
            ),
        ],
    }
    for key, more in (extra or {}).items():
        sections[key] = [*sections.get(key, []), *more]
    return FakeCorpus(index, sections, cessations={REG_OLD: date(2021, 3, 29)})


@pytest.fixture
def bond_spec() -> RuleTargetSpec:
    return RuleTargetSpec(
        rule_id="vic.bond.maximum",
        seeds=(Seed(ACT, "31"),),
        params=(
            ParamSpec("rent_threshold", "AUD_per_week"),
            ParamSpec("cap_months", "months"),
        ),
        keywords=("bond", "rent"),
        follow_refs=2,
        exclude_parts=("rooming house",),
    )


@pytest.fixture(scope="session")
def real_corpus() -> Corpus:
    """The actual corpus. Skips when the downloads are not present."""
    index = ROOT / "latch" / "legal" / "data" / "versions.json"
    raw = ROOT / "data" / "legal" / "raw"
    if not index.is_file() or not raw.is_dir():
        pytest.skip("no legal corpus on disk (data/legal/raw); run `python -m rulegen acquire`")
    return Corpus.open(root=ROOT)
