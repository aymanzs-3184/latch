"""Nothing unredacted is persisted, and prod refuses to start on stubs.

Covers the plan's test_no_unredacted_persisted and test_wiring_refuses_stubs_in_prod.
"""

import dataclasses
from collections.abc import Sequence
from typing import Literal

import pytest
from sqlalchemy import text

from latch.config import Settings
from latch.config.core import CoreSettings
from latch.config.rules import RulesSettings
from latch.contracts import (
    DocumentRef,
    PageText,
    RedactionResult,
    RenderedDocument,
    Word,
)
from latch.db.session import transaction
from latch.extraction.segment import FormSegmenter
from latch.jobs.runner import drain
from latch.jobs.wiring import Deps, build_deps, stub_names

from .helpers import SM, MemoryStore, job_row, queue_check

NAME = "John Citizen"
PLACEHOLDER = "[PERSON_1]"
LINES = ["1. Renter: John Citizen", "2. Rent: $620.00 per week", "3. Bond: $2,480.00"]


def _page(lines: list[str]) -> PageText:
    words = [
        Word(text=w, x0=0.1 + 0.05 * i, y0=0.1 + 0.03 * n, x1=0.14 + 0.05 * i, y1=0.11 + 0.03 * n)
        for n, line in enumerate(lines)
        for i, w in enumerate(line.split())
    ]
    return PageText(page=1, source="pdf_text_layer", text="\n".join(lines), words=tuple(words))


class NamedTextLayer:
    """A text layer whose page holds a renter's name, as a real lease would."""

    async def read(self, doc: DocumentRef, data: bytes) -> RenderedDocument:
        return RenderedDocument(pages=(_page(LINES),), page_images_png=(b"\x89PNG unredacted",))


class NameRedactor:
    """Replaces the name in text and boxes, and 'paints' the image."""

    def redact(self, pages: Sequence[PageText]) -> RedactionResult:
        def clean(s: str) -> str:
            return s.replace(NAME, PLACEHOLDER)

        out = []
        for p in pages:
            lines = [clean(line) for line in p.text.split("\n")]
            out.append(_page(lines))
        return RedactionResult(pages=tuple(out), spans=())

    def paint(self, images_png: Sequence[bytes], result: RedactionResult) -> tuple[bytes, ...]:
        return tuple(b"\x89PNG painted" for _ in images_png)


@pytest.mark.db
async def test_no_unredacted_text_persisted(
    clean_db: SM, store: MemoryStore, settings: Settings, deps: Deps
):
    deps = dataclasses.replace(
        deps,
        text_layer=NamedTextLayer(),
        redactor=NameRedactor(),
        segmenter=FormSegmenter(),  # real clauses, built from the stored (redacted) pages
    )
    job_id = await queue_check(clean_db, store)
    await drain(settings, deps)
    assert (await job_row(clean_db, job_id)).status.value == "succeeded"

    # every row of every table, as JSON text
    async with transaction(clean_db) as s:
        tables: list[str] = list(
            (
                await s.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
            ).scalars()
        )
        dump: list[str] = []
        for t in tables:
            rows = await s.execute(text(f'SELECT row_to_json(x)::text FROM "{t}" x'))
            dump.extend(rows.scalars())
    everything = "\n".join(dump)
    assert PLACEHOLDER in everything, "the redacted pages should have been saved"
    assert NAME not in everything

    derived = {k: v for k, v in store.objects.items() if k.startswith("derived/")}
    assert derived, "page images should have been written"
    assert all(v == b"\x89PNG painted" for v in derived.values())


# The two tests below need no database: build_deps only constructs clients, it doesn't
# connect. So they make their own Settings instead of the DB-creating `settings` fixture.


def test_prod_refuses_to_start_with_stubs():
    prod = Settings(core=CoreSettings(env="prod"), rules=RulesSettings(mode="real"))
    with pytest.raises(RuntimeError, match="refusing to start in prod with stubs"):
        build_deps(prod)


@pytest.mark.parametrize("mode", ["stub", "real"])
def test_stub_names_lists_what_is_still_a_stub(mode: Literal["stub", "real"]):
    names = stub_names(build_deps(Settings(rules=RulesSettings(mode=mode))))
    assert "redactor" not in names  # privacy shipped the real redactor
    assert "store" not in names
    assert ("engine" in names) == (mode == "stub")


def test_prod_refuses_an_overseas_model_when_the_policy_forbids_it(monkeypatch):
    """D26: with `overseas_model_processing=forbidden`, an unlisted model host stops startup."""
    from pydantic import SecretStr  # noqa: PLC0415

    from latch.config.extraction import ExtractionSettings  # noqa: PLC0415
    from latch.config.privacy import PrivacySettings  # noqa: PLC0415
    from latch.jobs import wiring  # noqa: PLC0415

    monkeypatch.setattr(wiring, "stub_names", lambda deps: [])  # isolate the residency check
    prod = Settings(
        core=CoreSettings(env="prod"),
        rules=RulesSettings(mode="real"),
        extraction=ExtractionSettings(mode="live", api_key=SecretStr("sk-test"), model_id="m"),
        privacy=PrivacySettings(overseas_model_processing="forbidden"),
    )
    with pytest.raises(RuntimeError, match=r"api\.openai\.com"):
        build_deps(prod)
