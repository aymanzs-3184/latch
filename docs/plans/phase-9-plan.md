# Phase 9 plan — legal corpus gaps (IMPLEMENTATION_PHASES P9.1–P9.3)

Written 2026-10-18. Plan → implement → verify, one task at a time; the workboard is updated as
each step lands. Workboard rule as in `phase-5-plan.md`.

## Workboard

| Task | Status | Notes |
|---|---|---|
| P9.1a `latch/legal/extract_pdf.py`: PDF → `SectionRecord` (pdfplumber, layout rules) | **done** | v054: 533 sections; v010: 441 (file truncated at s 472); rtr1998: 23-28 |
| P9.1b bridging: an unchanged section keeps the newer version's text (no spurious intervals) | **done** | `loose_key`, `bridge`, `records_for` |
| P9.1c wire into `ingest`, the offline snapshot, and rulegen (opt-in) | **done** | `RawRecords`; `LATCH_RULEGEN_PDF_FALLBACK=1` |
| P9.1d cross-check v054 (PDF) vs v055 (DOCX); tests | **done** | 533/533 ids, 527 bridged (98.9 %); 6 real amendments |
| P9.1e (found) python-docx drops `w:smartTag` words → `paragraph_text`, `PARSER_VERSION` 2 | **done** | "in right of , but" → "in right of Victoria, but"; rulegen cache re-parsed |
| P9.2 IOLA duplicate `38I`: later duplicates get `38I-2`, … | **done** | `suffix_duplicates` in both parsers |
| P9.3a `rttr2021vic` commencement 2021-03-29 in `sources.csv` (reg 3) | **done** | + `versions.json` row (other rows untouched) |
| P9.3b IOLA "Information Notice" files: quarantine + a verify guard | **done** | 25 moved to `_information_notices/`; `is_information_notice` |
| P9.3c licence: recorded as still open (a person must get it in writing) | open (🧑) | `docs/DATA.md` |

## P9.1 — PDF fallback

### What the PDFs look like (read from v010, v054 and the 1998 Regulations, 2026-10-18)

Text layer present (pdfplumber). A4, 595×842 pt. Body is 12 pt; running headers (Act title,
"No. 109 of 1997", Part, "s. 31") are 10 pt at top < 140; the page number is at top ≈ 728;
amendment side notes are 8 pt in the left (x ≈ 85) or right (x ≈ 463) margin; v010-era files have
a rotated "Authorised Version" watermark at x ≈ 64. Section headings start at x ≈ 164 with the
number ("31 What is the maximum bond?", "31. What …" in 1998), wrap at x ≈ 184; subsections at
190, paragraphs at 216, subparagraphs at 244, hanging continuations at 210/235/261. Line pitch
≈ 13.7 pt inside a paragraph, ≈ 20 pt between paragraphs. The em dash comes out as U+FFFD.
"Penalty:" is a numbering label the DOCX parser never sees, so it is dropped. The table of
provisions is 10 pt; "SCHEDULES"/"SCHEDULE n" and "ENDNOTES" end the Act.

### Design

- `extract_sections_pdf(path) -> list[SectionRecord]`: words → lines (keep 12 pt words with
  150 ≤ x0 < 460 and 140 < top < 715), lines → paragraphs (new paragraph on a pitch gap > 16.5,
  a label "(1)"/"(a)"/"(i)"/"(4A)", a heading or a "Penalty:" line; across a page break a line
  continues the paragraph unless it starts with a label or sits at a label column), paragraphs →
  sections (`HEADING_RE`-style number + heading at the heading column; Part/Division lines are
  context; stop at Schedules/Endnotes; "Repealed"/stars bodies are absent, as in the DOCX parser).
  Pure layout functions are unit-tested on synthetic lines; pdfplumber only feeds them.
- **Bridging** (`bridge(older, newer)`): PDF and DOCX typeset the same words differently
  (line breaks inside a paragraph, U+FFFD dashes, "Penalty:" labels, spacing). Hashing them
  raw would open a new interval for every section at the first DOCX version (2011-01-01) — a
  change in the law that never happened. So, walking from the newest version back, a section
  whose *loose key* (normalised text with all whitespace and the "Penalty:" label removed, and
  every dash unified) equals the newer version's is given the newer version's record verbatim.
  Words, digits and their order still decide equality, so a real amendment still opens an
  interval. `records_for(versions, load)` returns every version's records with bridging applied.
- `ingest`: PDF versions are no longer skipped; each instrument's versions are parsed (DOCX or
  PDF), bridged newest→oldest, then stored. The offline snapshot uses the same function.
- **rulegen** stays as it is by default: reaching back to 1998 creates new rule intervals that
  need new route A/B readings (P5). `rulegen/corpus.py` gains an opt-in
  (`LATCH_RULEGEN_PDF_FALLBACK=1`) that uses the same parser and bridging.

### Cross-check (v054 PDF vs v055 DOCX, 4½ months apart)

Report: sections in both, share bridged (loose-equal), and the list that differ, read by hand
to confirm they are real amendments or parser faults. Target: ≥ 95 % of v055's ids found in v054
and ≥ 90 % loose-equal. A slow test pins the measured numbers' floor.

## P9.2 — IOLA `38I`

Two 2013 Acts each inserted a s 38I (Heavy Vehicle National Law, No. 30/2013; Marine Safety
National Law, No. 36/2013). Decision: in a version with duplicate ids, the first in document order
keeps the id and each later one gets `-2`, `-3`, … (`38I`, `38I-2`), in the parser, with a warning
listing them. A citation to "38I" therefore resolves to the first (the one a reader finds first),
and both texts are stored. Known limit (recorded): if the first is ever repealed while the second
remains, the second's id changes; nothing cites IOLA today.

## P9.3 — data fixes

- `rttr2021vic` v001: reg 3 "These Regulations come into operation on 29 March 2021" → effective
  2021-03-29 in `sources.csv`. Reg 8: "These Regulations expire on 19 June 2021" — recorded in
  `rulegen/sources.yaml` notes; the legal index models no cessation for any instrument (revoked
  Regulations are handled by rulegen's `revoked_by`), so nothing else changes. Regenerate
  `versions.json`; check `rulegen verify --pack-only` and the date architecture test still pass.
- IOLA v051–v101 on disk are "Information Notice" DOCX files (the site serves a notice where only
  a PDF exists). They are not in `sources.csv`, so nothing ingests them; move them to
  `data/legal/raw/iola1984vic/_information_notices/` and make `verify` fail on any indexed DOCX
  whose opening text is an Information Notice. Downloading the PDFs needs `content.legislation.
  vic.gov.au`, which robots.txt disallows — that override is a person's decision (open).
- Licence in writing: a person must do it; recorded as open in `docs/DATA.md`.

## Done when

`latch/legal` tests (incl. slow cross-check) pass; `python -m latch.legal snapshot --offline`
reproduces the committed snapshot's 2011+ rows; rulegen `verify --pack-only` passes; handover in
`docs/phase-notes/legal.md`.
