# phase-notes/legal.md — handover

## Phase 1 (2026-10-01/02) — the temporal legal corpus is live

L1-L7 complete. `python -m latch.legal verify` is green against a database holding
**163 versions, 49,744 section rows and 2,732 intervals** across 7 instruments.

The thing to check if you want one number: `resolve(s44, on)` returns **60 days** for 2019
and 2024 and **90 days** for 2026. That is the 2025 reform, selected by date, from text
parsed out of the published DOCX files — the corpus working end to end.

### What exists

| File | What |
|---|---|
| `eras.py` | era boundaries + the renter/tenant vocabulary map. **Three other folders import this** — treat the public names as a contract, additive only |
| `versions.py` | the version index, `verify`, `in_force_on` |
| `extract_sections.py` / `normalise.py` | DOCX -> `SectionRecord`, and the hashing that ignores re-typesetting |
| `diff.py` | `build_intervals` + `coverage_problems` |
| `store.py` | the three `legal` tables |
| `citations.py` | `SqlCitationResolver`, `FileCitationResolver` |
| `worklist.py` | regenerates the block in `docs/LEGAL_REVIEW.md` |
| `__main__.py` | `ingest · derive · changed · verify · export · snapshot · worklist` |
| `rulegen/acquire.py` | RG1: discovery + download, honouring robots.txt |

`make legal-ingest`, `legal-derive`, `legal-verify`, `legal-changed VERSION=111`,
`legal-worklist`, `legal-snapshot SECTIONS=…`, `legal-export` are in `mk/legal.mk`.

### Three things that will bite you if you don't know them

**1. A version's identity is its label, not a number.** The Act's versions run 010-114 with
17 numbers missing and one lettered version, `079A`. There are 89 of them, not 114.
`version_label` (a string) is part of the primary key of `act_versions` and `act_sections`;
`version_no` is the numeric part, kept for ordering and for `Citation.act_version`, which
the contract types as `int`. A lettered version therefore cites as its base number — fine
today, since no rule cites a 2016 version. **`legal.md`'s "numbering contiguous 1..N" check
is wrong against real data**; `verify` checks monotonicity and reports the gaps as data.

**2. Parsing must stop at the Schedules as well as the Endnotes.** Schedule clauses are
also `Draft Heading 1` and renumber from 1, so without that stop v098 alone yields 17
section ids colliding with real sections. The 2011-era files mark schedules with
`Heading - SCHEDULE`/`Schedule No.` instead of a `Heading - PART` divider. With both
handled: 137 DOCX parsed, 0 errors, 0 duplicate ids outside `iola1984vic`.

**3. `Side Note` paragraphs are dropped on purpose.** They carry the amendment history
inline, so keeping them would move a section's hash whenever a *neighbouring* provision was
amended, filling `section_intervals` with rows representing no change in the law. There is
a test for exactly this.

### Open items for Phase 2

- **32 Act versions are PDF-only** (v010 1998 → v054 2010); the DOCX record starts at
  **v055 (2011-01-01)**. `rtr1998vic` is entirely PDF. `legal.md` asks for ingest from v010,
  which is not possible with python-docx alone. Intervals for the Act effectively begin in
  2011, so "unchanged since v055" means "since at least 2011", not since 1998. Needs the
  PDF fallback from `rule_authoring.md` §2 (Docling/pdfplumber). **Team decision.**
- **`iola1984vic` has two sections numbered `38I`** in 7 versions — real law (two 2013 Acts
  each inserted one), not a parse fault. They collide with the `act_sections` primary key;
  `replace_sections` currently keeps the first and warns. Needs a disambiguation rule
  **before Phase 2 relies on IOLA for time computation**.
- **25 `iola1984vic` files on disk are "Information Notice" documents, not the Act.** The
  replacements are listed in `B-implementation/download.md`.
- **`rttr2021vic` is skipped by `ingest`**: published as-made, so no commencement date, so
  it cannot be placed on a timeline. Needs its date supplied by hand.
- **Licence of the legislation text is not yet confirmed in writing** (`docs/DATA.md` §1).
  Do this before redistributing the raw files, even internally.

### For other bundles

- **A**: `Citation.verification` and `Timeline.bond_lodged_date` are still outstanding
  (`B-workaround/INTEGRATION.md` I-001, I-002, I-004). B consumes citations and never
  constructs one outside tests, so nothing in B changes when they land.
- **C**: the report should quote through `build_citation_resolver(settings)`. Set
  `LATCH_LEGAL__USE_SNAPSHOT=1` to resolve from the committed
  `sections_snapshot.jsonl` with no database — that is what report tests should use.
- **D**: `tests/architecture/test_rule_dates_match_act_versions.py` reads
  `latch/legal/data/versions.json`. Note it now carries `version_label` alongside
  `version_no`, and that the numbering legitimately has gaps.

## 2026-10-18 — offline snapshot (IMPLEMENTATION_PHASES P7.1)

`python -m latch.legal snapshot --sections … --offline` (`make legal-snapshot SECTIONS=… OFFLINE=1`)
builds `sections_snapshot.jsonl` from `data/legal/raw` with `extract_sections` + `build_intervals`
(`latch/legal/snapshot.py`), reusing rulegen's parse cache (`rulegen/out/sections`, matched by the
DOCX's sha256; read-only). Its rows equal the DB-built ones exactly (`test_snapshot.py`, slow).
The snapshot now holds s 3, 31, 44, 405, 406 and **539** (46 rows), i.e. every section the pack
cites.

## 2026-10-18 — IMPLEMENTATION_PHASES P9 (`docs/plans/phase-9-plan.md`)

**P9.1 PDF fallback** (`latch/legal/extract_pdf.py`). pdfplumber words → body lines (12 pt,
150-460 pt across, below the running header, above the page number; side notes are 8 pt and the
1998 watermark sits at x 64) → paragraphs (line pitch gap > 16.5 pt, labels "(1)"/"(a)"/"(iv)",
"Penalty:" lines; across a page break a line continues unless the previous paragraph ended a
sentence) → sections (number at x < 182, wrapped headings, "Division n—…" context including its
wrapped second line, stop at SCHEDULES/ENDNOTES). The DOCX never sees the "Penalty:" numbering
label, so it is dropped here too.
**Bridging**: `loose_key` = normalised heading + body with every whitespace, table bar and
"Penalty:" removed; `bridge(older, newer)` gives an unchanged section the newer version's record,
and `records_for(versions, load)` walks each instrument newest → oldest. So the PDF/DOCX boundary
opens no interval, while any change of words, digits or order still does.
Cross-check v054 (PDF) vs v055 (DOCX): **533/533 ids, 527 bridged (98.9 %)**; the 6 that differ
are real amendments (water-efficiency "A rating" → "prescribed rating system" in s 3, 69, 72, 181,
188; s 507A's list of Parts). `ingest` now loads PDF versions (no more "PDF only" skip), the
offline snapshot uses the same path (`RawRecords` + `records_for`), and rulegen can opt in with
`LATCH_RULEGEN_PDF_FALLBACK=1` (bridged the same way; off by default because pre-2011 rule
intervals would need new route A/B readings, P5).

**Found while cross-checking: python-docx dropped smart-tagged words.** `Paragraph.text` reads only
direct runs, so words Word wrapped in `w:smartTag` vanished from every DOCX version ("the Crown,
not only in right of , but…", "of caravan" for "Sale of caravan", IOLA place names): 18-45
sections per Act version (none of the sections the rule pack cites: the snapshot rows for s 3, 31, 44, 405, 406, 539 from 2011 are unchanged). `extract_sections.paragraph_text` descends
into smart tags, custom XML, simple fields, insertions and content controls; `PARSER_VERSION`
(now in `extract_sections`, imported by `rulegen/corpus.py`) is 2, so rulegen's section cache was
re-parsed (163 versions, 20 min). Checked afterwards: `rulegen discover` output byte-identical for
all 5 rules; `rulegen verify --pack-only` passes; 357 rulegen tests pass; every evidence quote that
was verbatim before is still verbatim (4 are not, identically under the old parser: non-majority
model samples with garbled tails, and one s 406 sentence labelled s 405).

**P9.2** both parsers store a repeated number as `<id>-2`, `<id>-3` (`suffix_duplicates`):
IOLA v110+ has `38I` (Heavy Vehicle National Law, No. 30/2013) and `38I-2` (Marine Safety, No.
36/2013). `LegalStore.replace_sections` keeps its duplicate guard.

**P9.3** `rttr2021vic` effective 2021-03-29 (its reg 3) in `sources.csv`; `versions.json` gained
that one row (existing rows untouched — regenerating them would only churn `retrieved_at`, which
comes from local file mtimes). Reg 8's expiry (19 June 2021) is noted in `rulegen/sources.yaml`,
not modelled. The 25 IOLA "Information Notice" files (v051-v101, never indexed) moved to
`data/legal/raw/iola1984vic/_information_notices/` with a README; `verify` now fails on any
indexed DOCX that is a notice (`versions.is_information_notice`). Licence in writing: still open.

Things that will bite you (new):
- `data/legal/raw/rta1997vic/v010.pdf` is incomplete (ends at printed page 215, s 472).
- Parsing a PDF version takes ~25 s; a full offline snapshot or `ingest` parses all 32 PDF Act
  versions (≈ 15 min). The PDF parse is not cached outside rulegen.
- Bumping `PARSER_VERSION` invalidates rulegen's whole section cache (≈ 20 min to rebuild).


## 2026-10-21 — s 40 in the citation snapshot (D32)
`make legal-snapshot SECTIONS=3,31,40,44,405,406,539 OFFLINE=1`: adds s 40 (5 rows) for
`vic.rent.advance`; the 62 existing rows are unchanged. 67 rows.
