"""L5/L6 — the store and the two citation resolvers.

The database tests are marked `db` and use the `sm` fixture from `latch.testing.db`
(Postgres on 5433). `FileCitationResolver` needs no database, so its tests always run.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest

from latch.contracts import Citation, SectionText
from latch.contracts.types import SectionId
from latch.legal.citations import FileCitationResolver, SqlCitationResolver
from latch.legal.diff import Interval, build_intervals
from latch.legal.extract_sections import SectionRecord
from latch.legal.store import LegalStore
from latch.legal.versions import VersionMeta, close_intervals

ACT = "rta1997vic"
RETRIEVED = datetime(2026, 10, 1, tzinfo=UTC)


@pytest.fixture
def act(request) -> str:
    """A unique instrument id per test.

    `latch.testing.db`'s `clean_db` truncates every table EXCEPT the legal partition, on
    purpose: the corpus is expensive to rebuild. So legal rows outlive a test, and each
    test needs its own instrument rather than a shared one.
    """
    return f"test-{request.node.name[:40]}"


def version(label: str, frm: date, act_id: str = ACT) -> VersionMeta:
    return VersionMeta(
        act_id=act_id,
        version_label=label,
        effective_from=frm,
        effective_to=None,
        source_url=f"https://example.invalid/{label}",
        document_url=f"https://example.invalid/{label}.docx",
        sha256="0" * 64,
        retrieved_at=RETRIEVED,
        filename=f"{act_id}/v{label}.docx",
    )


def version_for(act_id: str, label: str, frm: date) -> VersionMeta:
    """`version()` for an arbitrary instrument id."""
    return version(label, frm, act_id)


def citation(section_id: str, act_id: str = ACT) -> Citation:
    """A citation built so it works whether or not contract 1.1.0 (I-001) has landed.

    Before I-001 `Citation` stores `pending_review: bool`; after it, `verification`.
    Bundle B only ever consumes citations, so this helper keeps B's tests working across
    the change without B's own code needing to know.
    """
    fields = {"act_id": act_id, "section_id": SectionId(section_id), "act_version": None}
    if "verification" in Citation.model_fields:
        return Citation(**fields, verification="pending")
    return Citation(**fields, pending_review=True)


# --- FileCitationResolver: no database -------------------------------------------

SNAPSHOT_ROW = {
    "act_id": ACT,
    "section_id": "31",
    "heading": "What is the maximum bond?",
    "body": "(1) Subject to this Act, a person must not demand a bond exceeding...",
    "version_label": "098",
    "valid_from": "2021-03-29",
    "valid_to": None,
    "text_sha": "a" * 64,
}


@pytest.fixture
def snapshot(tmp_path):
    path = tmp_path / "sections_snapshot.jsonl"
    rows = [
        SNAPSHOT_ROW,
        {
            **SNAPSHOT_ROW,
            "section_id": "44",
            "heading": "Rent increases",
            "body": "at least 60 days notice",
            "valid_from": "2021-03-29",
            "valid_to": "2025-11-25",
            "text_sha": "b" * 64,
        },
        {
            **SNAPSHOT_ROW,
            "section_id": "44",
            "heading": "Rent increases",
            "body": "at least 90 days notice",
            "version_label": "111",
            "valid_from": "2025-11-25",
            "valid_to": None,
            "text_sha": "c" * 64,
        },
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8", newline="\n")
    return path


class TestFileCitationResolver:
    async def test_resolves_from_the_snapshot(self, snapshot):
        resolver = FileCitationResolver(snapshot)
        got = await resolver.resolve(citation("31"), date(2024, 3, 1))
        assert got is not None
        assert isinstance(got, SectionText)
        assert got.heading == "What is the maximum bond?"
        assert got.version_no == 98

    async def test_picks_the_text_in_force_on_the_date(self, snapshot):
        """The whole point: a 2024 lease sees 60 days, a 2026 one sees 90."""
        resolver = FileCitationResolver(snapshot)
        early = await resolver.resolve(citation("44"), date(2024, 3, 1))
        late = await resolver.resolve(citation("44"), date(2026, 1, 1))
        assert early is not None and "60 days" in early.body
        assert late is not None and "90 days" in late.body

    async def test_boundary_day_belongs_to_the_new_text(self, snapshot):
        resolver = FileCitationResolver(snapshot)
        before = await resolver.resolve(citation("44"), date(2025, 11, 24))
        on_day = await resolver.resolve(citation("44"), date(2025, 11, 25))
        assert before is not None and "60 days" in before.body
        assert on_day is not None and "90 days" in on_day.body

    async def test_before_the_corpus_reaches_returns_none(self, snapshot):
        """Honest None, never today's text presented as if it were 2019's."""
        resolver = FileCitationResolver(snapshot)
        assert await resolver.resolve(citation("31"), date(2019, 1, 1)) is None

    async def test_citation_without_a_section_is_none(self, snapshot):
        resolver = FileCitationResolver(snapshot)
        fields = {"act_id": ACT, "section_id": None, "act_version": None}
        if "verification" in Citation.model_fields:
            empty = Citation(**fields, verification="pending")
        else:
            empty = Citation(**fields, pending_review=True)
        assert await resolver.resolve(empty, date(2024, 3, 1)) is None

    async def test_unknown_section_is_none(self, snapshot):
        resolver = FileCitationResolver(snapshot)
        assert await resolver.resolve(citation("999"), date(2024, 3, 1)) is None

    async def test_a_different_instrument_does_not_match(self, snapshot):
        resolver = FileCitationResolver(snapshot)
        assert await resolver.resolve(citation("31", "rtr2021vic"), date(2024, 3, 1)) is None

    async def test_a_missing_snapshot_file_resolves_to_none(self, tmp_path):
        resolver = FileCitationResolver(tmp_path / "absent.jsonl")
        assert await resolver.resolve(citation("31"), date(2024, 3, 1)) is None


# --- LegalStore + SqlCitationResolver: needs Postgres -----------------------------


@pytest.mark.db
class TestLegalStore:
    async def test_round_trip_versions(self, sm, act):
        store = LegalStore(sm)
        versions = close_intervals(
            [
                version_for(act, "098", date(2021, 3, 29)),
                version_for(act, "111", date(2025, 11, 25)),
            ]
        )
        await store.upsert_versions(versions)
        stored = await store.versions(act)
        labels = [v.version_label for v in stored]
        assert "098" in labels and "111" in labels
        row = next(v for v in stored if v.version_label == "098")
        assert row.version_no == 98
        assert row.effective_to == date(2025, 11, 25)

    async def test_upsert_is_idempotent(self, sm, act):
        store = LegalStore(sm)
        versions = [version_for(act, "098", date(2021, 3, 29))]
        await store.upsert_versions(versions)
        before = len(await store.versions(act))
        await store.upsert_versions(versions)
        assert len(await store.versions(act)) == before

    async def test_a_lettered_version_is_distinct_from_its_base(self, sm, act):
        """079 and 079A are different consolidations four months apart."""
        store = LegalStore(sm)
        await store.upsert_versions(
            close_intervals(
                [
                    version_for(act, "079", date(2016, 6, 1)),
                    version_for(act, "079A", date(2016, 9, 30)),
                ]
            )
        )
        labels = [v.version_label for v in await store.versions(act)]
        assert "079" in labels and "079A" in labels

    async def test_replace_sections_drops_duplicates_with_a_warning(self, sm, act, caplog):
        """Two sections numbered 38I is real law; the PK can hold only one."""
        store = LegalStore(sm)
        await store.upsert_versions([version_for(act, "115", date(2020, 1, 1))])
        count = await store.replace_sections(
            act,
            "115",
            [
                SectionRecord("38I", "References to Heavy Vehicle National Law", "a"),
                SectionRecord("38I", "References to Marine Safety", "b"),
            ],
        )
        assert count == 1
        assert any("duplicate section 38I" in r.getMessage() for r in caplog.records)

    async def test_replace_sections_is_a_replacement(self, sm, act):
        store = LegalStore(sm)
        await store.upsert_versions([version_for(act, "098", date(2021, 3, 29))])
        await store.replace_sections(act, "098", [SectionRecord("31", "h", "first")])
        await store.replace_sections(act, "098", [SectionRecord("44", "h", "second")])
        shas = await store.section_shas(act)
        assert set(shas["098"]) == {"44"}

    async def test_section_shas_shape_matches_build_intervals(self, sm, act):
        store = LegalStore(sm)
        await store.upsert_versions(close_intervals([version_for(act, "098", date(2021, 3, 29))]))
        await store.replace_sections(act, "098", [SectionRecord("31", "h", "body")])
        shas = await store.section_shas(act)
        assert list(shas) == ["098"]
        assert "31" in shas["098"]

    async def test_replace_intervals_and_read_back(self, sm, act):
        store = LegalStore(sm)
        await store.replace_intervals(
            [
                Interval(act, "31", "a" * 64, date(2021, 3, 29), None, "098", "114"),
            ]
        )
        intervals = await store.intervals(act)
        assert len(intervals) == 1
        assert intervals[0].first_ver == "098"

    async def test_overlapping_intervals_are_rejected_by_the_database(self, sm, act):
        """The GiST exclusion constraint is the last line of defence."""
        store = LegalStore(sm)
        with pytest.raises(Exception, match=r"no_overlap|exclusion"):
            await store.replace_intervals(
                [
                    Interval(act, "31", "a" * 64, date(2021, 1, 1), date(2022, 1, 1), "1", "1"),
                    Interval(act, "31", "b" * 64, date(2021, 6, 1), None, "2", "2"),
                ]
            )

    async def test_changed_at(self, sm, act):
        store = LegalStore(sm)
        await store.replace_intervals(
            [
                Interval(act, "44", "a" * 64, date(2025, 11, 25), None, "111", "114"),
                Interval(act, "31", "b" * 64, date(2021, 3, 29), None, "098", "114"),
            ]
        )
        assert await store.changed_at(act, date(2025, 11, 25)) == ["44"]


@pytest.mark.db
class TestSqlCitationResolver:
    async def _load(self, sm, act) -> None:
        store = LegalStore(sm)
        await store.upsert_versions(
            close_intervals(
                [
                    version_for(act, "098", date(2021, 3, 29)),
                    version_for(act, "111", date(2025, 11, 25)),
                ]
            )
        )
        await store.replace_sections(
            act,
            "098",
            [
                SectionRecord("44", "Rent increases", "at least 60 days notice"),
            ],
        )
        await store.replace_sections(
            act,
            "111",
            [
                SectionRecord("44", "Rent increases", "at least 90 days notice"),
            ],
        )
        shas = await store.section_shas(act)
        versions = close_intervals(
            [
                version_for(act, "098", date(2021, 3, 29)),
                version_for(act, "111", date(2025, 11, 25)),
            ]
        )
        await store.replace_intervals(build_intervals(versions, shas))

    async def test_resolves_the_text_in_force(self, sm, act):
        await self._load(sm, act)
        resolver = SqlCitationResolver(sm)
        early = await resolver.resolve(citation("44", act), date(2024, 3, 1))
        late = await resolver.resolve(citation("44", act), date(2026, 1, 1))
        assert early is not None and "60 days" in early.body
        assert late is not None and "90 days" in late.body
        assert early.version_no == 98
        assert late.version_no == 111

    async def test_returns_none_before_the_corpus_starts(self, sm, act):
        await self._load(sm, act)
        resolver = SqlCitationResolver(sm)
        assert await resolver.resolve(citation("44", act), date(2019, 1, 1)) is None

    async def test_caches_repeated_lookups(self, sm, act):
        await self._load(sm, act)
        resolver = SqlCitationResolver(sm)
        first = await resolver.resolve(citation("44", act), date(2024, 3, 1))
        second = await resolver.resolve(citation("44", act), date(2024, 3, 1))
        assert first == second
