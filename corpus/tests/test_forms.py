"""Prescribed-form templates (P4.3): built from the Regulations, every slot filled, stable bytes."""

from __future__ import annotations

import random
import shutil
import subprocess
from pathlib import Path

import pytest
from docxtpl import DocxTemplate  # type: ignore[import-untyped]  # ships no type information

from corpus import forms, generate
from corpus.inject import load_bank
from corpus.oracle import Oracle
from latch.contracts import Era, FieldName, PageText, Word

NEEDS_RAW = pytest.mark.skipif(
    not all(s.source.is_file() for s in forms.SOURCES.values()),
    reason="no legal corpus on disk (data/legal/raw); run `python -m rulegen acquire`",
)


def _libreoffice() -> bool:
    if shutil.which("soffice") or shutil.which("libreoffice"):
        return True
    if not shutil.which("docker"):
        return False
    probe = subprocess.run(
        ["docker", "image", "inspect", "latch-corpus"], capture_output=True, check=False
    )
    return probe.returncode == 0


@pytest.fixture(scope="module")
def built() -> dict[str, dict[str, int]]:
    return forms.build_templates()


@NEEDS_RAW
def test_every_slot_and_box_of_each_form_is_mapped(built: dict[str, dict[str, int]]) -> None:
    # build_template raises on an unmapped "[insert ...]" or a box without a name
    assert built["form1-2021"]["boxes"] == 20
    assert built["pre2021"]["boxes"] == 4
    for counts in built.values():
        assert counts["agreement_date"] >= 1 and counts["bond_amount"] == 1


@NEEDS_RAW
def test_a_rebuilt_template_has_the_same_bytes(built: dict[str, dict[str, int]]) -> None:
    before = {name: forms.template_sha256(name) for name in forms.SOURCES}
    forms.build_templates()
    assert {name: forms.template_sha256(name) for name in forms.SOURCES} == before


@NEEDS_RAW
@pytest.mark.parametrize("era", list(Era))
def test_the_context_fills_every_placeholder_of_the_eras_form(
    built: dict[str, dict[str, int]], era: Era
) -> None:
    oracle, bank = Oracle(), load_bank()
    index = next(i for i in range(200) if generate.draw_lease(i, 7, oracle, bank)[0].era is era)
    spec, parties, clauses, _ = generate.draw_lease(index, 7, oracle, bank)
    ctx, printed = forms.context(spec, parties, clauses, random.Random(0))
    template = DocxTemplate(str(forms.SOURCES[forms.ERA_TEMPLATE[era]].path))
    missing = set(template.get_undeclared_template_variables()) - set(ctx) - {"item"}
    assert not missing
    assert {FieldName.AGREEMENT_DATE, FieldName.BOND_AMOUNT, FieldName.RENT_AMOUNT} <= set(printed)


def test_pdf_dates_and_ids_are_pinned_without_moving_any_offset() -> None:
    a = b"%PDF-1.6\n/CreationDate(D:20261017093011+11'00')\ntrailer<</ID [<0A1B2C> <3D4E5F>]>>"
    b = b"%PDF-1.6\n/CreationDate(D:20251231235959+01'00')\ntrailer<</ID [<FFFFFF> <EEEEEE>]>>"
    assert forms.normalise_pdf(a) == forms.normalise_pdf(b)
    assert len(forms.normalise_pdf(a)) == len(a)


def _page(*tokens: str) -> PageText:
    words = tuple(
        Word(text=t, x0=i * 0.05, y0=0.1, x1=i * 0.05 + 0.04, y1=0.12) for i, t in enumerate(tokens)
    )
    return PageText(page=1, source="pdf_text_layer", text=" ".join(tokens), words=words)


def test_a_value_is_boxed_after_its_own_label() -> None:
    """A bond of exactly one month's rent: the same digits twice, boxed where each belongs."""
    page = _page("Rent", "amount", "($)", "1,932.67", "per", "month", "Bond", "amount", "1,932.67")
    boxes = forms.find_boxes(
        [page], {FieldName.RENT_AMOUNT: "1,932.67", FieldName.BOND_AMOUNT: "1,932.67"}
    )
    rent, bond = boxes[FieldName.RENT_AMOUNT], boxes[FieldName.BOND_AMOUNT]
    assert rent is not None and bond is not None
    assert rent.x0 == pytest.approx(0.15) and bond.x0 == pytest.approx(0.40)
    assert boxes[FieldName.END_DATE] is None


@NEEDS_RAW
@pytest.mark.slow
@pytest.mark.skipif(not _libreoffice(), reason="no LibreOffice (PATH or the latch-corpus image)")
def test_a_form_lease_renders_and_reads_back(
    tmp_path: Path, built: dict[str, dict[str, int]]
) -> None:
    cases = generate.build_form_cases(
        1, 7, out_dir=tmp_path, oracle=Oracle(), bank=load_bank(), tiers=("clean",)
    )
    (case,) = cases
    assert case.case_id.endswith("-form-clean") and case.template in forms.SOURCES
    pdf = (tmp_path / case.document).read_bytes()
    text = "\n".join(p.text for p in forms.read_layout(pdf))
    for name in (FieldName.RENT_AMOUNT, FieldName.BOND_AMOUNT, FieldName.AGREEMENT_DATE):
        assert case.field_boxes[name] is not None, name
    assert "S.R. No." not in text  # the Regulations' running footer is not part of the form
    again = generate.build_form_cases(
        1, 7, out_dir=tmp_path / "again", oracle=Oracle(), bank=load_bank(), tiers=("clean",)
    )
    assert again[0].document_sha256 == case.document_sha256
