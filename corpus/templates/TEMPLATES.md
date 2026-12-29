# corpus/templates — the prescribed lease forms as docxtpl templates

Built by `python -m corpus.forms` (`corpus/forms.py`, IMPLEMENTATION_PHASES P4.3) from the
authorised DOCX of the Regulations in the legal corpus (`data/legal/raw`, fetched by
`python -m rulegen acquire`). The `.docx` files here are **not committed** (see Licence); every
machine with the legal corpus rebuilds them byte for byte (fixed zip timestamps and order).

| template | form | source file | in force | used for corpus era | sha256 of the built template |
|---|---|---|---|---|---|
| `form1-2021` | Form 1, Residential rental agreement of no more than 5 years | `rtr2021vic/v001.docx` | 2021-03-29 → 2022-06-01 | `from_2021_03_29` | `cdff4e38adbe3168…` * |
| `form1-2025` | the same form as amended | `rtr2021vic/v005.docx` | 2025-11-25 → 2026-02-10 | `from_2025_11_25` | `81303746625cb5f8…` * |
| `pre2021` | Form 1, Residential tenancy agreement | `rtr2019vic/v002.docx` | 2019-06-19 → 2021-03-29 | `pre_2021` | `232ca7964cba7e1a…` * |

\* As built on 2026-10-17. The hashes change whenever `corpus/forms.py`'s template edits change; `test_forms.py` checks
that a rebuild reproduces whatever the current code builds, and each forms manifest record carries
its template's sha256 (`template_sha256`), so a record always names the exact template it used.
Source-file hashes are in `latch/legal/data/versions.json`.

Retrieved 2026-10-01 from legislation.vic.gov.au (the `retrieved_at` of each version there).

## Edits made to the source (all by code, `corpus/forms.py: build_template`)

1. Everything outside Form 1 (from the "Form 1" heading to the "Form 2" heading of Schedule 1)
   is removed, as are the Regulations' running headers and footers ("Schedule 4—Rental minimum
   standards", "S.R. No. 3/2021") and their side notes (amendment history, e.g. "Sch. 1 Form 2
   amended by S.R. No. 123/2025 reg. 11."). What is left is the form as a person fills it in.
2. Every `[insert …]` slot becomes a docxtpl placeholder (`forms._FORM1_SLOTS`,
   `forms._PRE2021_SLOTS`). A slot that occurs more than once (the 2019 form's five
   `[insert date]`s) is mapped by position, in document order. The build fails on any slot
   left unmapped.
3. Every Wingdings tick-box becomes a placeholder rendered ☒ or ☐ in DejaVu Sans.
4. The 2019 form's "*weekly / *fortnightly / *monthly" lines (each marked "*delete if
   inapplicable") become docxtpl paragraph conditions, so a filled form keeps only the chosen
   one, as a person would by striking the others out.
5. "[insert additional terms]" becomes one paragraph per additional term.

No wording of a form is changed.

## Licence (P4.3's 🧑 item, settled 2026-10-17 by AI analysis; not legal advice)

- The copyright notice of legislation.vic.gov.au (https://legislation.vic.gov.au/copyright,
  checked 2026-10-17) says copyright in Victorian legislation is held by the Government Printer,
  that electronic versions are published for personal use, and that reproduction is limited to
  what the Copyright Act 1968 (Cth) allows; enquiries go to the Office of the Chief Parliamentary
  Counsel (ocpc@vic.gov.au). It grants no open (Creative Commons) licence.
- A prescribed form exists to be filled in and used. Filling it in to make synthetic test
  documents, locally, is that use; distributing copies of the legislation's text is not.
- Therefore: the templates and every rendered form lease stay on the machine that made them
  (`corpus/templates/*.docx` is gitignored; `corpus/out/` already is), exactly like
  `data/legal/raw`, which the team already does not commit (`docs/DATA.md` §1). What **is**
  committed is code, this note, and `corpus/manifest_forms.jsonl` (values, boxes and hashes,
  none of the form's text).
- Revisit if the team wants to publish form-based test documents: ask OCPC for permission first.

## Fonts and LibreOffice

Rendering needs LibreOffice: `soffice` on PATH, or the image from `Dockerfile.corpus`
(`docker build -f Dockerfile.corpus -t latch-corpus .`; Debian bookworm, LibreOffice 7.4.7.2,
DejaVu and Liberation fonts). Fonts change the layout and so every box and hash; the LibreOffice
version is recorded in each record's `generator_version` (`forms-1+lo7.4.7.2`). PDFs are
normalised (`forms.normalise_pdf`: dates, file ids and LibreOffice's `/DocChecksum` pinned at the
same length) so two renders of one lease are byte-identical.

## Known simplification

Every pre-2021 lease is rendered on the 2019 form, including leases made before it commenced
(2019-06-19), when the 2008 Regulations' form applied. The fields Latch reads (rent, period,
bond, the three dates) are on both, which is what the corpus measures.
