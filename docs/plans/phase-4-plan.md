# Phase 4 plan — corpus scan and photo tiers (IMPLEMENTATION_PHASES P4.1–P4.3)

Written 2026-10-17. Plan → implement → verify, one task at a time. Status is kept in the
workboard below and updated as each step lands.

## Workboard rule (from the project owner, 2026-10-17)

> Human verification is a later stage. Any structural change or issue in the core stack (rule
> engine, corpus, legal documents) is resolved by the AI in this session, with the reasoning
> written down. 🧑 markers are not a reason to stop: do the technical work, record the decision,
> and leave only physical actions (accounts, signatures, devices) for a person.

## Workboard

| Task | Status | Notes |
|---|---|---|
| P4.1 `corpus/degrade.py` (scan + photo) | **done** | 10 tests; same seed → same bytes |
| P4.2 manifest regen + OCR sidecars + per-tier recall | **done** | 360 records, clean block byte-identical; scan failed the 99 % recall gate (98.85 %) → three redactor fixes → 99.89 % |
| P4.3 real-form templates (optional) | deferred to after P5 | needs LibreOffice in Docker |

## P4.1 — `corpus/degrade.py`

**Input**: a clean-tier PDF (bytes) + its `field_boxes` + a seed string. **Output**: an
image-only PDF, the transformed `field_boxes`, and (photo) `occluded_fields`.

1. **Rasterise** with `pypdfium2` (bundles its own PDFium and standard-14 fonts, so a page
   renders the same on every machine with the locked version). Scan 200 dpi, photo 150 dpi.
   corpus may not import `latch.extraction`, so it renders itself.
2. **Scan tier** (grayscale): rotate U(−1.5°, +1.5°) about the page centre (affine `M`),
   paper-tone background, contrast 0.85, Gaussian noise σ≈4, slight blur (σ 0.5), JPEG q=85,
   one JPEG per page in an image-only PDF at 200 dpi.
3. **Photo tier** (colour): page placed on a textured desk, perspective warp (random corner
   offsets ≈ ±4 % of the frame, i.e. a few degrees of keystone), small in-plane rotation folded
   into the homography `H`, uneven lighting (a linear gradient ×0.6–1.0 in a random direction +
   a soft radial vignette), crop to a frame that keeps the page edge visible, blur σ 0.5–1.2,
   JPEG q 40–80. 10 % of cases get a "finger" occluder (a skin-toned ellipse over one page
   corner); `occluded_fields` = truth boxes it overlaps. A box pushed outside the frame is also
   occluded.
4. **Boxes**: each `BBox` corner is mapped with `M` (scan) or `H` (photo) in pixel space, the
   axis-aligned hull is taken and normalised by the output image size. Fields on pages without
   a box stay `None`.
5. **Determinism**: one `numpy.random.Generator` per (seed, base id, tier) from
   `SeedSequence(sha256(...))`; PDFs written with fixed creation/modification dates. Same
   seed → same bytes (tested).
6. `generate.py` gains `--tiers clean,scan,photo` (default all three). The clean tier's random
   streams are untouched (its bytes and records must not move: seed 7 stays). Scan/photo records
   copy the clean record and replace `case_id`, `tier`, `document`, `document_sha256`,
   `field_boxes`, `occluded_fields`, `generator_version="degrade-1"`.

Dependencies: `pypdfium2` and `pillow` added to the `corpus` group in `pyproject.toml` (both
already locked for `extraction`).

**Tests** (`corpus/tests/test_degrade.py`): determinism (bytes), image-only output (no text
layer: pdfplumber finds < 50 chars), page count kept, transformed boxes stay inside [0,1] and
still cover the printed value (pixel check: the box region of the degraded page is darker than
the page background), occluder → `occluded_fields`, scan rotation of 0 gives boxes equal to the
clean ones within rounding.

## P4.2 — regenerate, OCR, per-tier recall

1. `python -m corpus.generate` → 360 records (120 × clean/scan/photo), clean block first so
   lines 1–120 are byte-identical to the current manifest.
2. OCR sidecars: privacy's recall test reads `<case>.pages.json`; for scan/photo that must be
   what the **real** `TextLayer` reads (tesseract), not the layout's exact text. A new
   `latch/evaluation/sidecars.py` (`python -m latch.evaluation.sidecars`) runs
   `build_text_layer(settings)` over every non-clean case and writes the sidecars. It lives in
   evaluation because corpus may not import extraction; evaluation reads every public factory.
3. Recall test: per-tier `record_property` and a per-tier table in the log; gate stays ≥ 99 % on
   clean and scan, photo reported.
4. Corpus tests updated for 360 records (each tier present per base id, clean block unchanged).
5. Record OCR recall + field survival numbers in `docs/phase-notes/corpus.md`.

## P4.3 (optional) — real prescribed forms

Decide after P4.1/P4.2 based on what the toolchain allows (LibreOffice is not installed on this
machine; Docker is). Licence question resolved by analysis, recorded in `TEMPLATES.md`.

## Done when

`pytest corpus latch/privacy` passes; `python -m corpus.generate` twice gives identical bytes;
the manifest has all three tiers; recall per tier is recorded.
