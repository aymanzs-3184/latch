# Phase notes — extraction

Branch `extraction/vlm-slice` (off `bundle-a/phase-1`). Tasks E1–E7 and E9 done.
E8 (segmenter) done on `bundle-a/phase-2`: see "Segmenter" below.

## What's real now

| Mode (`LATCH_EXTRACTION__MODE`) | Text layer | Extractor |
|---|---|---|
| `stub` (default) | stub | stub |
| `live` | `TextLayer` | `VlmExtractor(OpenAIClient)` |
| `record` | `TextLayer` | `VlmExtractor(RecordingClient(OpenAIClient))` |
| `replay` | `TextLayer` | `VlmExtractor(ReplayClient)`, no network |

`build_text_layer` now returns the real reader in every mode except `stub`.

## Deviations from `docs/plans/extraction.md`

1. **Provider is OpenAI, not Anthropic.** It's the key the team has. The client is
   `vlm/openai_client.py`: Chat Completions, strict Structured Outputs, and plain `httpx`,
   so `pyproject.toml` is unchanged. `settings.extraction.provider` now defaults to
   `"openai"`; `"anthropic"` raises `NotImplementedError` until someone writes that client.
   This needs a `docs/DECISIONS.md` entry, which takes two approvals.
2. **Hybrid input.** For pages with a real PDF text layer (`source="pdf_text_layer"`), the
   model gets that text as well as the page image, in `<page_text>` tags. Scans and
   photos are image-only. `VLMClient.complete_json` gained a `page_texts` argument
   (extraction-internal, not a contract). `locate` still checks every money/date value,
   so an invented or converted number is still capped at 0.5.
3. **Fillable PDFs.** Values typed into unflattened form fields live in widget
   annotations. The text layer reads them (`_form_field_words`), and `render` calls
   `init_forms()` so they're drawn on the page image too.
4. **Invalid samples.** A sample that fails schema validation can't win a field vote and
   isn't counted in the not-a-lease vote. If every sample is invalid, the extractor raises
   `VlmUnavailable` (transient) instead of `NotALease` (permanent). The plan's version
   would have failed a real lease permanently when two of three responses were junk.
5. **Agreement is floored**, not rounded (2/3 → 0.66), to match the plan's table and the
   contract fixtures.
6. **`locate` boundary is stricter.** It also rejects a match followed by `[.,/]digit`,
   so the whole-dollar form `620` doesn't match inside `620.50`.
7. **Missing tesseract degrades to an empty OCR page** and logs `ocr_unavailable`. It
   doesn't crash. Every value then fails the text check and goes to the student.
   Install tesseract anywhere photos are processed. On Windows
   (`winget install UB-Mannheim.TesseractOCR`) it isn't on PATH, so set
   `LATCH_EXTRACTION__TESSERACT_CMD`. `test_real_ocr_on_photo_finds_values` runs the real
   binary when it's installed and is skipped otherwise.

## For other folders

- **evaluation:** the cassette key and file format are unchanged. The record and replay
  clients refuse an empty `DocumentRef.sha256`, so make sure the harness passes it.
  Cassettes recorded now hold OpenAI responses.
- **jobs:** error class names are as mapped in `latch/jobs/errors.py`. `UnreadableDocument`
  codes are `too_many_pages`, `corrupt_pdf`, `corrupt_image` and `unsupported_type`.

## Running live

```
LATCH_EXTRACTION__MODE=live
LATCH_EXTRACTION__MODEL_ID=<dated snapshot that accepts images, temperature, json_schema>
LATCH_EXTRACTION__API_KEY=sk-...
```

The smoke test is `pytest -m network latch/extraction/tests/test_openai_client.py`.
Redaction is still a stub, so send **synthetic documents only**.

## Segmenter (E8, `segment.py`)

`FormSegmenter` follows the plan's six steps. `build_segmenter` returns it in every mode
except `stub` (same switch as the text layer). Choices the plan left open:

- **Preamble is dropped.** Text before the first item heading (form title, Act reference,
  "Date of agreement") is not a clause, matching `fixtures/clauses.json`.
- **Numbered additional terms.** Inside the additional-terms section, `1.`, `A1.`, `(a)`,
  `-`, `*`, bullets and en dashes start a term. A line numbered as the *next Form 1 item*
  ends the section (e.g. "3. Signatures" after item 2).
- **"Blank-line paragraphs"** become vertical gaps: the text layer has no blank lines, so a
  gap over 1.8x the tightest line gap on the page starts a new paragraph.
- **The < 20 char merge applies only to additional-terms / fallback pieces**, never to
  Form 1 items, otherwise "Renter: [PERSON_2]" (18 chars) would vanish into item 1.
- **Furniture** needs at least 2 pages; digits are ignored, so "Page 2 of 6" repeats.
- `fixtures/clauses.json` has no clause for item 7 (urgent repairs) although `pages.json`
  has the line. The segmenter emits it; the test compares only the overlapping clauses.
- Real Form 1s restart their numbering in Part B (standard terms). With the sequence guard
  those lines join the last clause. Check against corpus leases once `corpus/` has some.

## Test documents (`tests/fixtures/`)

Synthetic only, made by `python -m latch.extraction.tests.fixtures.make_fixtures`
(seeded, byte-reproducible): a 3-page text lease, the same lease as a scan, a phone photo
of page 1, and an electricity bill. `expected.json` has the true values. The weekly lease
has a bond-maximum breach and two review clauses, so it's also a good live/demo document.
`test_fixture_documents.py` runs them through the text layer, locate and the segmenter;
the real-OCR checks run only where tesseract is installed.

## Fix: OCR lines on tilted pages (2026-10-05)

Found by the live run of `lease_weekly_scan.pdf`. `_ocr` grouped words by tesseract's
(block, par, line), but `_page_text` then regrouped them by top edge. Mapped back onto a
page tilted ~1.5 deg, one line's words differ in height by more than the 0.6% tolerance,
so lines were cut up and interleaved: item 1 swallowed items 2-11 and the additional terms
were scrambled. Extraction was unaffected (the model reads the image; `locate` matches
single tokens), but the clause text for the classifier was garbage. Now `_ocr` returns
lines and only the PDF text layer regroups by top edge. Regression tests:
`test_ocr_keeps_tesseracts_lines_on_a_tilted_page` (fake tesseract) and
`test_real_ocr_scan_segments_like_the_clean_pdf` (real tesseract, skipped without it).

Also: a line that is only "Page N" / "Page N of M" is now always furniture, so a one-page
photo's footer doesn't end up in the last clause.

Live results 2026-10-05 (gpt-5.4-2026-03-05): the scan and the photo both gave all six
fields right, 3/3 agreement, every money/date value found in the OCR text.

## 2026-10-17 — IMPLEMENTATION_PHASES P0.4: item 7 is in the contract fixture

`latch/contracts/fixtures/clauses.json` now carries Form 1 item 7 ("Urgent repairs: contact the
rental provider on [PHONE_1]") as `c0006`, with the bbox the segmenter computes from
`pages.json`; the two additional terms moved to `c0007`/`c0008`, and `labels.json`,
`determination_breach.json` and `report_en.json` moved with them (contract-fixture change: two
approvals). `test_segment.py::test_golden_matches_fixture` now compares the segmenter's whole
output with the fixture (ids, ordinals, item refs, sections, boxes; text where not redacted);
the overlap-only workaround is gone. Request file closed.

## 2026-10-17 — `locate`: a bare whole number no longer matches a list number, postcode or placeholder

Found while testing the P5.2 recorder (`latch/evaluation/tests/test_record.py`): a model reading
of bond **$1.00** on a corpus lease passed the text check with full confidence, because the bare
whole-dollar form "1" matched the list number "1." of "1. Rental provider details". The same
form would let a misread **$3,000** bond pass on the postcode in "Melbourne VIC 3000", and after
redaction "1" matched inside "[PHONE_1]". A misread value that passes the text check is a
confident error, the one thing the gate exists to stop.

Fix (`locate.py`): money forms with a "$", cents or a thousands comma match as before; a **bare**
whole number now also needs no letter/underscore before it, no full stop after it, and no
state name before it ("vic", "victoria", "nsw", …). "Rent ($) 620" still matches. Seven new
cases in `test_normalise_locate.py::test_locate_money_boundaries`; all extraction tests pass.

## 2026-10-19 — Word (.docx) uploads (D28)

`convert.py`: `docx_to_pdf()` posts the file to Gotenberg (`/forms/libreoffice/convert`) and
returns PDF bytes; `TextLayer._read_sync` converts a `.docx` first and then takes the PDF path
unchanged. New settings `docx_converter_url` (default `http://localhost:3100`, the
`gotenberg` service in `docker-compose.yml`) and `docx_convert_timeout_s`. New error
`ConverterUnavailable` (deliberately not in the jobs `ERROR_MAP`). Tests in `test_convert.py`
use an `httpx.MockTransport`; one `network` test hits a running Gotenberg on localhost.

## 2026-10-20 — Segmentation from the document's structure (D29, contract 1.3.0)

Branch `extraction/structured-segmentation`. Step 1 of the follow-up to the 20 Oct
synthetic-lease evaluation (segmenter defects S1-S6).

- **Contract 1.3.0:** `Word.bold` and `Word.paragraph` (optional; defaults mean unknown).
  Request: `docs/requests/2026-10-20-extraction-to-contracts-word-layout-hints.md`. Needs
  two approvals.
- **`convert.py`** asks Gotenberg for PDF/UA (`pdfua=true`), so LibreOffice tags each Word
  paragraph. Checked against the real `gotenberg:8.20.1` container: single-spaced
  paragraphs, a wrapped paragraph, a Word-numbered list item and a bold run all come back
  with the right ids/flags (`test_convert.py::test_real_gotenberg_keeps_word_paragraphs`,
  `-m network`).
- **`text_layer.py`** fills both hints for PDF text-layer words. `bold` comes from the font
  name. `paragraph` is the PDF object number of the structure element above the word's
  marked content (walking up past inline Span/Link; a list item LI wins, so "1." and its
  text share one id). It's the same on every page a paragraph spans. Untagged PDFs and OCR
  give the defaults. A malformed structure tree only loses the hint.
- **`segment.py`** (rewritten around one `_split` for loose text):
  - S1: a term on the "Additional Terms:" line is kept.
  - S2/S3: a lease is a Form 1 only if its numbered headings *before* additional terms
    mostly read like Form 1 items. Otherwise nothing is dropped as preamble and a numbered
    list is a list of terms (`section="unknown"`).
  - S4: source paragraphs split single-spaced text. Without tags, a "Label: value" line
    starts a clause.
  - S5: a bold heading starts a clause and keeps the paragraph under it. Without bold, a
    one-line heading (clause code or Title Case) merges forward into the next clause.
  - S6: signature lines (`/s/`, "Signature: ____") are furniture, and a short
    "Signed by each party:" line ends the terms.
  - Also: sub-numbered terms ("8.1 ...") are list items. This is why the 2026-10-17
    alignment request saw 0/473: the corpus numbers its terms 8.1, 8.2, which matched
    nothing, so all terms and the signature block became one clause.
- **Scoring:** `make score-segments` (`python -m latch.extraction.score_segments`). On the
  corpus clean tier (120 leases): exact clause matches **0/475 → 470/475**, segments holding
  2+ gold clauses 119 → 0. The remaining 5 aren't printed on the page
  (`docs/requests/2026-10-20-extraction-to-corpus-pre2021-terms-not-printed.md`). This
  answers `2026-10-17-evaluation-to-extraction-corpus-clause-alignment.md`; evaluation can
  re-run its offline report.
- **Not done yet:** scoring on the external 80 leases and the 375 bundle-1 gold clauses
  (`proposed_clause_labels.jsonl`). Those files aren't in the repo. `score_segments` reads
  manifest-shaped JSONL (`document` + `clauses[].text`), so that file needs a small
  conversion or a second loader. Docling as an alternative `Segmenter` (step 4) is not
  started.
- **Follow-ups done on the same branch** (folder lanes are no longer enforced, so these
  were edited directly):
  - `latch/privacy/redact.py`: a placeholder keeps the hints of the words it replaces
    (`paragraph` of the first, `bold` if all were).
  - `latch/report/compose.py` `heading_duplicates()`: a safety net for when segmentation
    can't keep a heading with its body (e.g. a photo). A flagged clause of at most 8 words
    is left out of the report when the clause next to it is longer, flagged, and in the
    same category. Two real clauses side by side are both kept (L003 has three adjacent
    fee clauses).
  - The 2026-10-17 alignment request has a resolution section.
- **Scored on the external 80 leases** (segmentation only, no model calls; teammate's
  `harness/score.py` matching rules). Old segmenter (master) → this branch:

  | | old | new |
  |---|---|---|
  | Expected issues the segmenter dropped (never classified) | 6 | **0** |
  | Bundle 2 issues only "found" inside a clause holding most of the lease | 18 | **0** |
  | Expected issues in a clean clause of their own (b1 / b2 / b3) | 63 / 6 / 79 | 63 / 28 / 81 |
  | Bundle 1 gold clauses (375) cut exactly, allowing its heading in front | 280 | **375** |
  | Bundle 1 gold clauses buried in a bigger clause | 95 | 0 |
  | Bundle 1 clauses in total (heading duplicates gone) | 1236 | 802 |

  Found and fixed on the way (T02): a wrapped Word table cell was split, and the next row
  glued on, because lines were compared by their first word's paragraph. Now the previous
  line's *last* paragraph is compared with the next line's *first*, and a short row the
  source keeps as its own paragraph isn't merged into the row above
  (`test_wrapped_table_cell_stays_one_clause`).

## 2026-10-20 — claude-cli route: prompt passed as a file (Windows)

On Windows `shutil.which("claude")` finds the npm shim `claude.CMD`, and cmd.exe cuts its
arguments at the first newline. `--system-prompt <multi-line prompt>` therefore silently dropped
every flag after it, `--json-schema` included: the session had no `StructuredOutput` tool, the
model answered in prose, extraction samples came back `{}` (`VlmUnavailable: no valid sample`)
and the llm classifier fell back to keywords on every lease. Both CLI clients
(`vlm/claude_cli_client.py`, `latch/classifier/claude_cli.py`) now write the prompt to a file in
the call's empty temp folder and pass `--system-prompt-file`; no argument contains a newline
(tests assert it). Cassette keys are unchanged.

Also for anyone re-running the external harness (`run_external.py` from the test zip): its
extraction `mode: "record"` calls the model every time and overwrites the cassettes, despite its
docstring. Use `replay` for extraction (the cassettes are keyed by file hash, so they still
apply) and leave the classifier on `llm`, which replays on a hit and calls only on a miss.

## 2026-10-21 — D32 lease facts (synthetic-lease evaluation step 3)
- Prompt `extract_v2` (default) asks for ten lease facts (contract 1.5.0); `normalise.duration`,
  `money_total`, `has_currency`, `bond_lodgement`. `other_security_amount` is located part by part.
- Known limit: only the first `max_pages_to_model` (6) pages reach the model; a lease fact on a
  later page of a long Form 1 is missed. Re-run the external 80-lease harness with extract_v2
  (needs a fresh recording) before raising it.

## 2026-10-22 — Step 4: Docling side by side (D33: not adopted)
Docling 2.141.0 in a separate venv (its torch pins differ from ours), fast TableFormer (the
accurate model would not download), no OCR. Scored with the D29 matching rules on bundle 1
(375 gold), the corpus clean tier (475 gold) and the bundle 2/3 issue snippets: FormSegmenter
375 / 470 / 23+80, Docling 367 / 47 / 23+81. Docling merges numbered term lists in the corpus
PDFs (110 segments hold 2+ gold clauses) and is ~1000x slower. Nothing changed in `latch/`.
One bundle-3 snippet is not found in FormSegmenter's output at all (Docling finds it), worth
a look next time someone works on segment.py.
