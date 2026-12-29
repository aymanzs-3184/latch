# Corpus — K2 manifest schema

Status: initial implementation, pending team review.

Implemented:
- `ExpectedRule`, `ManifestClause`, and `ManifestCase` in `corpus/schema.py`.
- Frozen Pydantic models with unknown fields rejected.
- Canonical validation for money, dates, and rent periods.
- `ci_subset` flag, defaulting to false.
- Three JSONL fixtures representing one fictional lease across clean, scan, and photo tiers.

Validation passed:
- `uv run --locked ruff check corpus/schema.py corpus/tests/test_schema.py`
- `uv run --locked mypy corpus/schema.py corpus/tests/test_schema.py`
- `uv run --locked pytest corpus/tests -q` — 15 passed.

Limitations:
- Fixture document paths and hashes are placeholders; no corresponding PDFs exist.
- Expected outcomes are format fixtures, not independently verified legal answers.
- Full-project checks and `make e2e-stub` have not been run.

Next:
- Confirm the schema with the evaluation implementation.
- Implement templates, sampling, and the independent oracle.
## 2026-10-08 — clean-tier generator, oracle, committed manifest (I-007b / I-013)

`python -m corpus.generate` writes `corpus/manifest.jsonl` (120 cases, seed 7, committed) and,
in the gitignored `corpus/out/`, one text-layer PDF plus its `<case>.pages.json` per case.

- `sample.py` draws compliant leases (era weights, 15% within 7 days of 2021-03-29 /
  2024-07-01 / 2025-11-25, log-normal rent, 10% above $900, 10% bond in the tolerance band,
  ~40% rent-increase dates, ~40% bond dates). Per-case `random.Random` seeded from a string.
- `oracle.py` is independent of `latch.rules` (a test checks the imports). Values come from
  `rulegen/out/independent_params.yaml` via `oracle_params.py`; a `null` there leaves the rule
  out of `expected_rules` for that case (not covered), never filled in by hand. That is why
  `vic.bond.maximum` has 52 expectations, not 120: route B abstained on the $900 threshold
  outside 2021-03-29..2024-07-01. Version numbers come from the pack YAML read as data.
- `inject.py`: at most one breach per case (35%), kept only if the oracle then sees exactly
  that breach; 2-6 clauses from `clause_bank/bank.yaml` (AI-written, synthetic, training-only);
  fake PII from built-in lists (Faker's output changes between versions).
- `render.py`: our own wording of the Form 1 / pre-2021 structure in Courier, so word boxes
  and `field_boxes` are exact. Checked: `latch.extraction.text_layer` reads every PDF back to
  the same text, boxes within 1e-4.
- Checked once by hand (not committed, corpus may not import the engine): the real engine in
  evaluation mode agrees with the oracle on all 412 expectations, outcome and version.
- Privacy's recall test passes against this manifest with no env override.

Not done (still the plan's K1/K5/K6): the docxtpl templates, LibreOffice rendering,
`Dockerfile.corpus`, and the scan/photo tiers. B's stand-in (`B-workaround/data/corpus/`) and
the `LATCH_EVALUATION__*` lines in B's env files can now be deleted (I-013).
If the pack changes, re-run `python -m rulegen independent` first: the oracle refuses a stale key.

## 2026-10-17 — P4.1/P4.2: scan and photo tiers (IMPLEMENTATION_PHASES P4)

Plan and workboard: `docs/plans/phase-4-plan.md`.

**`corpus/degrade.py`** turns each clean PDF into two image-only PDFs:
- **scan** (200 dpi, grey): tilt U(±1.5°), contrast ×0.85, noise σ 4, blur σ 0.5, JPEG q 85.
- **photo** (150 dpi, colour): the page on a desk under a random homography (corner jitter ±4 %
  of the frame, roll ±3°), linear light gradient ×0.6–1.0 in a random direction plus a vignette,
  blur σ 0.5–1.2, JPEG q 40–80; 10 % of photos have a thumb at a side edge.
- `field_boxes` are moved with the same matrix (corner mapping, axis-aligned hull, normalised to
  the output image). A box the thumb covers, or one pushed out of frame, goes to
  `occluded_fields` (3 photo cases in the committed manifest; a box out of frame becomes None).
- Rasterised with `pypdfium2` (own PDFium + fonts, so machine-independent). One numpy generator
  per (seed, base id, tier), fixed PDF dates: same seed → same bytes (tested). `pypdfium2` and
  `pillow` were added to the `corpus` dependency group (`pyproject.toml`, `uv.lock` relocked).

**Manifest**: 360 records, clean block (lines 1–120) first and **byte-identical to before**
(checked with `cmp`), then 120 scan, then 120 photo. Scan/photo records copy the clean record
and change only `case_id`, `tier`, `generator_version="degrade-1"`, `document`,
`document_sha256`, `field_boxes`, `occluded_fields`. `python -m corpus.generate --tiers clean`
still writes the clean tier alone; `make corpus` writes all three (~3.5 min on a laptop).

**OCR sidecars** (`python -m latch.evaluation.sidecars`, `make eval-sidecars`): a scan or photo
has no text layer, so its `<case>.pages.json` is what the production `TextLayer` (tesseract
5.5.3 after deskew) reads. Lives in evaluation because corpus may not import extraction; refuses
to run without tesseract (an empty OCR would silently empty every sidecar).

**Numbers on this corpus (2026-10-17, tesseract 5.5.3, `tessdata_fast` eng):**

| tier | printed lease values read back verbatim | redaction recall before the fix | after |
|---|---|---|---|
| clean | 570/570 (100 %) | 1052/1052 (100 %) | 1052/1052 (100 %) |
| scan | 553/570 (97.0 %) | 863/873 (98.85 %) — **below the 99 % gate** | 872/873 (99.89 %) |
| photo | 534/570 (93.7 %) | 761/805 (94.5 %) | 796/805 (98.9 %), not gated |

No lease field is destroyed by redaction on any tier. The scan tier failed privacy's gate on
first contact; the three causes and their fixes are in `docs/phase-notes/privacy.md` (2026-10-17).
What still leaks: one scan and nine photos where OCR separated a name from every label that
introduced it (e.g. "Name;" alone on a line, the name on the next).

Tests: `corpus/tests/test_degrade.py` (determinism, image-only, page count, boxes still cover
ink, out-of-frame → None, thumb → occluded), `test_generate.py` (360 records, clean block first,
every lease in every tier with identical truth, tier regeneration equals the committed record),
`latch/evaluation/tests/test_sidecars.py`.

## 2026-10-17 — P4.3: the same leases on the prescribed forms

`corpus/forms.py` + `Dockerfile.corpus` + `corpus/templates/TEMPLATES.md`.
- **Templates** (`python -m corpus.forms`, `make corpus-templates`): Form 1 cut out of the
  authorised Regulations DOCX in `data/legal/raw` — RTR 2021 v001 (`form1-2021`), v005
  (`form1-2025`) and RTR 2019 v002 (`pre2021`). Every `[insert …]` slot (35 / 35 / 23) and tick-box
  (20 / 20 / 4) becomes a docxtpl placeholder; the build fails on an unmapped slot. Headers,
  footers and side notes (amendment history) are removed. Rebuilds are byte-identical.
- **Licence** (the 🧑 item), settled by analysis: legislation.vic.gov.au grants no open licence
  (Government Printer copyright, Copyright Act limits), so the built templates and rendered form
  leases are **gitignored**, like `data/legal/raw`; only code, notes and the manifest (values,
  boxes, hashes) are committed. Details and the OCPC contact in `TEMPLATES.md`.
- **Rendering** (`python -m corpus.generate --forms`, `make corpus-forms`): the same 120 leases
  (same `draw_lease`, so the same truth and expected outcomes) filled by docxtpl, converted by
  LibreOffice 7.4.7.2 (`soffice` on PATH or the `latch-corpus` image), PDFs normalised (dates,
  ids, `/DocChecksum`) so a re-render is byte-identical, text layer read back with pdfplumber,
  each value boxed after its own label (a bond equal to one month's rent is not boxed on the
  rent). Scan/photo tiers come from `degrade.py` as for the builtin corpus. Records go to
  `corpus/manifest_forms.jsonl`, ids `<base>-form-<tier>`; `manifest.jsonl` is untouched.
- The real Form 1 is 13 pages (Parts A–E); the 2019 form 5. All pre-2021 leases use the 2019
  form, including those made under the 2008 form (same six fields; noted in TEMPLATES.md).

Tests: `corpus/tests/test_forms.py` (every slot mapped, stable rebuild, every placeholder filled
per era, PDF normalisation, label-anchored boxes, and — with LibreOffice — a render read back
and re-rendered to the same bytes).
