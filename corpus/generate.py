"""Generate the corpus: PDFs in corpus/out/ and corpus/manifest.jsonl.

    python -m corpus.generate                      # 120 leases x clean/scan/photo, seed 7
    python -m corpus.generate --n 300 --seed 11
    python -m corpus.generate --tiers clean        # the clean tier only
    python -m corpus.generate --only syn-000042    # regenerate one case's files

Same seed -> byte-identical PDFs, pages.json files and manifest. The PDFs are not committed
(corpus/out/ is gitignored); the manifest is, and records each PDF's sha256.

The manifest lists every clean case first, then every scan case, then every photo case, so the
clean block reads the same whichever tiers are generated. Scan and photo cases are the clean
lease degraded (`corpus/degrade.py`); they carry no `pages.json` of their own, because what a
reader gets from them is OCR: `python -m latch.evaluation.sidecars` writes those.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import logging
import random
from collections import Counter
from pathlib import Path
from typing import Final

from pydantic import TypeAdapter

from corpus import degrade, forms, render
from corpus.inject import Parties, inject_clauses, inject_pii, inject_rule_breach, load_bank
from corpus.oracle import Oracle
from corpus.sample import CaseSpec, draw
from corpus.schema import ManifestCase, ManifestClause
from latch.contracts import Era, FieldName, PageText, canonical

log = logging.getLogger(__name__)

ROOT: Final = Path(__file__).resolve().parent.parent
GENERATOR_VERSION: Final = "clean-1"
DEGRADE_VERSION: Final = "degrade-1"
ALL_TIERS: Final = ("clean", *degrade.TIERS)
DEFAULT_N: Final = 120
DEFAULT_SEED: Final = 7
CI_SUBSET: Final = 60  # the first N base cases are tagged ci_subset (plan budget note)
PAGES = TypeAdapter(list[PageText])


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _truth_fields(spec: CaseSpec) -> dict[FieldName, str | None]:
    """The six fields as canonical strings (what extraction should return)."""
    values: dict[FieldName, str | None] = {
        FieldName.RENT_AMOUNT: str(spec.rent_amount),
        FieldName.RENT_PERIOD: spec.rent_period,
        FieldName.BOND_AMOUNT: str(spec.bond_amount),
        FieldName.AGREEMENT_DATE: spec.agreement_date.isoformat(),
        FieldName.START_DATE: spec.start_date.isoformat(),
        FieldName.END_DATE: spec.end_date.isoformat() if spec.end_date else None,
    }
    return {name: canonical(name, v) if v is not None else None for name, v in values.items()}


def draw_lease(
    index: int, seed: int, oracle: Oracle, bank: list[dict[str, str]]
) -> tuple[CaseSpec, Parties, list[ManifestClause], random.Random]:
    """One lease and its parties and terms, plus the generator the builtin layout continues
    with. Every renderer (builtin or a prescribed form) draws the same lease from here."""
    spec = draw(seed, index)
    # A second generator for everything after sampling, so sampling stays stable on its own.
    rng = random.Random(f"latch-corpus:{seed}:{index}:inject")  # noqa: S311 — test data
    inject_rule_breach(spec, oracle, rng)
    parties = inject_pii(rng)
    clauses = inject_clauses(spec, bank, rng)
    return spec, parties, clauses, rng


def build_case(
    index: int, seed: int, oracle: Oracle, bank: list[dict[str, str]], out_dir: Path
) -> ManifestCase:
    """Draw, inject, render and write one clean-tier case; return its manifest record."""
    spec, parties, clauses, rng = draw_lease(index, seed, oracle, bank)
    layout = render.layout_lease(spec, parties, clauses, rng)
    pdf = render.pdf_bytes(layout)
    case_id = f"{spec.base_id}-clean"
    document = f"{case_id}.pdf"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / document).write_bytes(pdf)
    pages = PAGES.dump_json(render.page_texts(layout), indent=1)
    (out_dir / f"{case_id}.pages.json").write_bytes(pages + b"\n")

    template = "builtin-pre2021" if spec.era is Era.PRE_2021 else "builtin-form1-2021"
    return ManifestCase(
        case_id=case_id,
        base_id=spec.base_id,
        source="synthetic",
        tier="clean",
        era=spec.era,
        seed=seed,
        generator_version=GENERATOR_VERSION,
        template=template,
        # The "template" is the layout code itself, so hash it: a layout change shows here.
        template_sha256=_sha256(Path(render.__file__).read_bytes().replace(b"\r\n", b"\n")),
        document=document,
        document_sha256=_sha256(pdf),
        content_type="application/pdf",
        truth_fields=_truth_fields(spec),
        truth_timeline=spec.timeline,
        field_boxes=render.field_boxes(layout),
        injected=spec.injected,
        clauses=clauses,
        expected_rules=oracle.expected(spec),
        pii=list(dict.fromkeys(parties.pii)),
        addresses=[parties.premises],
        ci_subset=index < CI_SUBSET,
    )


def build_tier(clean: ManifestCase, tier: degrade.Tier, out_dir: Path) -> ManifestCase:
    """The `tier` version of an already written clean case (its PDF must be in `out_dir`)."""
    pdf = (out_dir / clean.document).read_bytes()
    rng = degrade.rng_for(clean.seed, clean.base_id, tier)
    result = degrade.degrade(pdf, clean.field_boxes, tier, rng)
    case_id = f"{clean.base_id}-{tier}"
    document = f"{case_id}.pdf"
    (out_dir / document).write_bytes(result.pdf)
    return clean.model_copy(
        update={
            "case_id": case_id,
            "tier": tier,
            "generator_version": DEGRADE_VERSION,
            "document": document,
            "document_sha256": _sha256(result.pdf),
            "field_boxes": result.field_boxes,
            "occluded_fields": result.occluded_fields,
        }
    )


def build_form_cases(
    n: int, seed: int, *, out_dir: Path, oracle: Oracle, bank: list[dict[str, str]],
    tiers: tuple[str, ...] = ALL_TIERS,
) -> list[ManifestCase]:  # fmt: skip
    """The same `n` leases on the prescribed forms (`corpus/forms.py`, P4.3), every tier.

    Case ids are `<base>-form-<tier>`, written to `manifest_forms.jsonl`, so the builtin corpus
    (and its seed-7 bytes) is untouched. Needs LibreOffice (on PATH or `Dockerfile.corpus`) and
    the templates built from `data/legal/raw` (`python -m corpus.forms`).
    """
    work = out_dir / "forms-docx"
    work.mkdir(parents=True, exist_ok=True)
    filled: list[tuple[int, CaseSpec, Parties, list[ManifestClause], forms.Filled]] = []
    for i in range(n):
        spec, parties, clauses, _rng = draw_lease(i, seed, oracle, bank)
        form_rng = random.Random(f"latch-corpus:{seed}:{i}:form")  # noqa: S311 — test data
        f = forms.fill(spec, parties, clauses, form_rng)
        (work / f"{spec.base_id}-form-clean.docx").write_bytes(f.docx)
        filled.append((i, spec, parties, clauses, f))
    forms.convert(work, [f"{s.base_id}-form-clean" for _i, s, _p, _c, _f in filled])
    version = f"forms-1+lo{forms.libreoffice_version()}"
    clean: list[ManifestCase] = []
    for i, spec, parties, clauses, f in filled:
        case_id = f"{spec.base_id}-form-clean"
        pdf = forms.normalise_pdf((work / f"{case_id}.pdf").read_bytes())
        document = f"{case_id}.pdf"
        (out_dir / document).write_bytes(pdf)
        pages = forms.read_layout(pdf)
        (out_dir / f"{case_id}.pages.json").write_bytes(PAGES.dump_json(pages, indent=1) + b"\n")
        clean.append(
            ManifestCase(
                case_id=case_id, base_id=spec.base_id, source="synthetic", tier="clean",
                era=spec.era, seed=seed, generator_version=version, template=f.template,
                template_sha256=forms.template_sha256(f.template), document=document,
                document_sha256=_sha256(pdf), content_type="application/pdf",
                truth_fields=_truth_fields(spec), truth_timeline=spec.timeline,
                field_boxes=forms.find_boxes(pages, f.printed), injected=spec.injected,
                clauses=clauses, expected_rules=oracle.expected(spec),
                pii=list(dict.fromkeys(parties.pii)), addresses=[parties.premises],
                ci_subset=i < CI_SUBSET,
            )
        )  # fmt: skip
    cases = list(clean) if "clean" in tiers else []
    for tier in degrade.TIERS:
        if tier in tiers:
            cases += [_form_tier(c, tier, out_dir) for c in clean]
    return cases


def _form_tier(clean: ManifestCase, tier: degrade.Tier, out_dir: Path) -> ManifestCase:
    built = build_tier(clean, tier, out_dir)
    case_id = clean.case_id.replace("-clean", f"-{tier}")
    document = f"{case_id}.pdf"
    (out_dir / built.document).replace(out_dir / document)
    return built.model_copy(
        update={"case_id": case_id, "document": document,
                "generator_version": f"{clean.generator_version}+{DEGRADE_VERSION}"}
    )  # fmt: skip


def build_all(
    n: int, seed: int, tiers: tuple[str, ...], *, out_dir: Path, oracle: Oracle,
    bank: list[dict[str, str]],
) -> list[ManifestCase]:  # fmt: skip
    """Every case of every requested tier, clean block first."""
    clean = [build_case(i, seed, oracle, bank, out_dir) for i in range(n)]
    cases = list(clean) if "clean" in tiers else []
    for tier in degrade.TIERS:
        if tier in tiers:
            cases += [build_tier(c, tier, out_dir) for c in clean]
    return cases


def annotate_addresses(manifest: Path, out_dir: Path) -> int:
    """Fill `addresses` in an existing manifest without rebuilding any document (P8.2).

    The premises is read from each case's clean-tier text layer (`<base>-clean.pages.json`, the
    exact text `render` printed: "Address: <premises>" under the Premises heading). Re-drawing
    the parties is not safe for an old manifest: the injection generator's sequence depends on
    the oracle, which has changed since the manifest was written. Every other field is kept.
    Returns the number of records written.
    """
    premises: dict[str, str] = {}
    out: list[str] = []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        case = ManifestCase.model_validate_json(line)
        if case.base_id not in premises:
            sidecar = out_dir / f"{case.base_id}-clean.pages.json"
            premises[case.base_id] = _printed_premises(sidecar)
        record = case.model_copy(update={"addresses": [premises[case.base_id]]})
        out.append(record.model_dump_json())
    manifest.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")
    return len(out)


def _printed_premises(pages_json: Path) -> str:
    """The premises address printed on a clean-tier lease (see `render._add_lease_terms`)."""
    pages = PAGES.validate_json(pages_json.read_text(encoding="utf-8"))
    lines = [line.strip() for page in pages for line in page.text.splitlines()]
    for heading, value in itertools.pairwise(lines):
        if heading.endswith("Premises") and value.startswith("Address: "):
            return value.removeprefix("Address: ")
    raise ValueError(f"no premises address in {pages_json}")


def summary(cases: list[ManifestCase]) -> str:
    """Counts by (rule, outcome) and by era — enough to see every cell is exercised."""
    cells: Counter[str] = Counter()
    for case in cases:
        for rule_id, expected in case.expected_rules.items():
            cells[f"{rule_id} {expected.outcome.value}"] += 1
    eras = Counter(case.era.value for case in cases)
    tiers = Counter(case.tier for case in cases)
    occluded = sum(bool(case.occluded_fields) for case in cases)
    lines = [f"{n:4d}  {cell}" for cell, n in sorted(cells.items())]
    lines += [f"{n:4d}  era {era}" for era, n in sorted(eras.items())]
    lines += [f"{n:4d}  tier {tier}" for tier, n in sorted(tiers.items())]
    lines.append(f"{occluded:4d}  cases with an occluded field")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m corpus.generate")
    parser.add_argument("--n", type=int, default=DEFAULT_N)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--out", type=Path, default=ROOT / "corpus" / "out")
    parser.add_argument("--manifest", type=Path, default=ROOT / "corpus" / "manifest.jsonl")
    parser.add_argument("--tiers", default=",".join(ALL_TIERS), help="e.g. clean,scan,photo")
    parser.add_argument("--only", help="regenerate one base id's files; manifest untouched")
    parser.add_argument(
        "--forms", action="store_true", help="render on the prescribed forms (manifest_forms)"
    )
    parser.add_argument(
        "--annotate-addresses",
        action="store_true",
        help="fill `addresses` in the existing manifest; no document is rebuilt",
    )
    args = parser.parse_args(argv)
    if args.annotate_addresses:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
        log.info(
            "annotated %d cases in %s", annotate_addresses(args.manifest, args.out), args.manifest
        )
        return 0
    tiers = tuple(t.strip() for t in args.tiers.split(",") if t.strip())
    unknown = set(tiers) - set(ALL_TIERS)
    if unknown:
        parser.error(f"unknown tier(s): {sorted(unknown)}")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")

    oracle = Oracle()
    bank = load_bank()
    if args.forms:
        cases = build_form_cases(
            args.n, args.seed, out_dir=args.out, oracle=oracle, bank=bank, tiers=tiers
        )
        path = args.manifest.with_name("manifest_forms.jsonl")
        lines = [c.model_dump_json() for c in cases]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        log.info("wrote %d form cases to %s", len(cases), path)
        log.info("expected outcomes:\n%s", summary(cases))
        return 0
    if args.only:
        index = int(args.only.removeprefix("syn-"))
        clean = build_case(index, args.seed, oracle, bank, args.out)
        for tier in degrade.TIERS:
            if tier in tiers:
                build_tier(clean, tier, args.out)
        return 0

    cases = build_all(args.n, args.seed, tiers, out_dir=args.out, oracle=oracle, bank=bank)
    lines = [case.model_dump_json() for case in cases]
    args.manifest.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    log.info("wrote %d cases to %s", len(cases), args.manifest)
    log.info("expected outcomes:\n%s", summary(cases))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
