# DATA.md — datasets, provenance and known gaps

Owner: bundle B (legal). One entry per dataset: where it came from, when, under what
licence, what was done to it, and what is wrong with it.

---

## 1. Victorian legislation — consolidated versions

**Source.** `https://www.legislation.vic.gov.au`, the official Victorian legislation site.
Retrieved **2026-10-01**.

**URL patterns** (recorded here because `legal.md` says not to guess them):

| What | Pattern |
|---|---|
| Version history | `https://www.legislation.vic.gov.au/in-force/acts/<slug>` — also `/repealed-revoked/statutory-rules/<slug>` for revoked instruments and `/as-made/statutory-rules/<slug>` for as-made ones |
| One version | `<index-url>/<NNN>` where `NNN` is the version label, e.g. `/098`, `/079A` |
| The file itself | `https://content.legislation.vic.gov.au/sites/default/files/<YYYY-MM>/<code>.docx` |

**Download links are never constructed.** A real one is
`.../a05e8062-8831-3533-9799-87cc6ca1fb78_97-109a055.docx` — a UUID prefix, a code that
tracks neither the version nor its date, and a `<YYYY-MM>` folder that is not the
commencement month. Every link is read off the version page by `rulegen/acquire.py`.

**robots.txt.** `www.legislation.vic.gov.au` allows the index and version pages and asks
for `Crawl-delay: 2`. `content.legislation.vic.gov.au`, which serves every file, is
`User-agent: * / Disallow: /`. The version metadata was harvested from the allowed pages at
the 2-second delay; the files themselves were downloaded by hand by the repository owner. `rulegen/acquire.py` consults `robots.txt` per host
and refuses a disallowed fetch unless explicitly overridden.

**Licence.** The site publishes authorised versions under the Victorian Government's
copyright terms. **Not yet confirmed in writing — do this before redistributing the raw
files, even internally** (`legal.md` requires it). The files are gitignored, so nothing is
redistributed through this repository today.

### Instruments and coverage

| `instrument_id` | Instrument | Versions | DOCX | PDF-only | Ingested |
|---|---|---|---|---|---|
| `rta1997vic` | Residential Tenancies Act 1997 | 89 | 57 | 32 | 89 versions, 57 with text |
| `rtr2021vic` | Residential Tenancies Regulations 2021 | 9 | 9 | 0 | 9 |
| `rtr2019vic` | Residential Tenancies Regulations 2019 (revoked) | 2 | 2 | 0 | 2 |
| `rtr2008vic` | Residential Tenancies Regulations 2008 (revoked) | 14 | 11 | 3 | 14 |
| `rtr1998vic` | Residential Tenancies Regulations 1998 (revoked) | 7 | 0 | 7 | 7, no text |
| `rttr2021vic` | RT (Amendment Act 2018) Transitional Regulations | 1 | 1 | 0 | skipped, no date |
| `iola1984vic` | Interpretation of Legislation Act 1984 | 54 | 29 | 25 | 29 |
| `pha1993vic` | Public Holidays Act 1993 | 13 | 3 | 10 | 13, 3 with text |

Totals: **189 files, 93 MB**, in `data/legal/raw/<instrument_id>/vNNN.<ext>` (gitignored).
`latch/legal/data/versions.json` records every file's sha256 so anyone can re-download and
verify; `latch/legal/data/sources.csv` is the input to `ingest`.

Loaded into the database: **163 versions, 49,744 section rows, 2,732 intervals.**

### Version labels are not a sequence

Three facts about the real index that nothing in the code may assume away:

- The Act's versions run **010 to 114 with 17 numbers missing** (013-019, 028, 029,
  036-039, 058, 059, 068, 069). There are **89** versions, not 114.
- One version carries a letter: **079A**, between 079 (1 Jun 2016) and 080 (20 Oct 2016).
- The numbering therefore identifies a version; it does not count them.

So a version's identity in this corpus is its **label** (a string), which is part of the
primary key of `act_versions` and `act_sections`. `version_no` is kept alongside as the
numeric part, for ordering and for `Citation.act_version`, which the frozen contract types
as `int`.

**Known limitation:** a lettered version cites as its base number — `079A` appears in a
`Citation` as version 79. No rule currently cites a 2016 version, so nothing is wrong
today. If one ever does, `Citation.act_version` needs to become a string, which is a
contract change.

`verify` deliberately checks **monotonicity, not contiguity**. `legal.md` asks for
"numbering contiguous 1..N"; that fails on correct data, so the check is that version
numbers and commencement dates strictly increase, that each version's `effective_to`
equals the next one's `effective_from`, and that the two pinned dates hold. Gaps are
reported by `missing_numbers()` as data.

**Pinned dates, confirmed against the site 2026-10-01:** RTA **v098 = 2021-03-29** and
**v111 = 2025-11-25**. `verify` fails loudly if either moves.

### DOCX paragraph styles

Read off v055, v098 and v114 of the Act and v001 of the 2021 Regulations. `extract_sections`
keys on these:

| Style | What it is | Treatment |
|---|---|---|
| `Draft Heading 1` | section heading, text `"\t31\tWhat is the maximum bond?"` (tab-separated) | starts a section |
| `Draft Heading 2` / `3` / `4` | subsection `(1)`, paragraph `(a)`, subparagraph `(i)` | body |
| `Body Section (Sub)` | body text where there is no subsection number | body |
| `Draft Penalty 2`, `Draft Definition 2`, `Draft Section Note` | penalties, definitions, notes | body |
| `Stars` | `* * * * *`, left where a provision was repealed | body; a section with only this is absent |
| `Side Note` | "S. 31 amended by No. 45/2018 s. 23" | **dropped** |
| `Shoulder Reference` | marginal reference | **dropped** |
| `toc 1` / `2` / `3` | front table of provisions | **dropped** |
| `Heading - PART`, `Heading - DIVISION` | Part/Division headings | context only |
| `Heading - ENDNOTES`, `Heading - SCHEDULE`, `Schedule No.` | start of endnotes/schedules | **stop** |

**Side notes are dropped on purpose.** They carry the amendment history inline, so a
section's hash would move whenever a *neighbouring* provision was amended, filling
`section_intervals` with rows representing no change in the law.

**Two boundaries matter.** Parsing stops at the endnotes and at the schedules. Schedule
clauses are also `Draft Heading 1` and renumber from 1, so without the schedule stop,
v098 alone produces 17 section ids that collide with real sections. The 2011-era files mark
schedules with `Heading - SCHEDULE` / `Schedule No.` rather than a `Heading - PART`
divider; both spellings are handled.

Result: **137 DOCX parsed, 0 errors, 0 duplicate section ids** in every instrument except
`iola1984vic` (below). Section counts grow as the Act grows: v055 → 533, v098 → 957,
v114 → 1006.

### Transformations

`text_sha = sha256(normalise(heading) + "\n" + normalise(body))`, where `normalise` applies
NFKC, unifies quotes/dashes/exotic spaces, strips footnote markers, collapses runs of
whitespace within a line and collapses blank lines. Digits, letters and word order are never
touched. The point is that **a formatting-only change must not create a new interval**.

Intervals are **half-open**: `valid_from` inclusive, `valid_to` exclusive, so the version
commencing on a boundary day owns that day and no day is covered twice.

### Known gaps

1. **32 Act versions are PDF-only — v010 (1998) through v054 (2010).** Since 2026-10-18
   (P9.1) they are parsed by the PDF fallback (`latch/legal/extract_pdf.py`, pdfplumber +
   layout rules) and **bridged**: a section whose words equal the next version's (ignoring
   typesetting) carries that version's text, so the PDF/DOCX boundary opens no interval.
   Cross-check v054 (PDF) vs v055 (DOCX): all 533 section ids found, 527 (98.9 %) bridged;
   the 6 that differ are real amendments (the water-efficiency "A rating" change in s 3, 69,
   72, 181, 188, and s 507A). `ingest` and the offline snapshot use it; rulegen only with
   `LATCH_RULEGEN_PDF_FALLBACK=1`, because pre-2011 intervals need new model readings.
   **v010.pdf on disk is incomplete**: it ends at printed page 215 (s 472), so sections
   473 onwards first appear at v011. Replacing it needs the file host that robots.txt
   disallows (a person's call).
2. **`rtr1998vic` is entirely PDF** (7 of 7): parsed by the same fallback (23-28
   regulations per version).
3. **`pha1993vic` is mostly PDF** (10 of 13).
4. **25 `iola1984vic` files on disk were the wrong document** (v051-v101, pre-2011, none
   in `sources.csv`). Those version pages offer an "Information Notice" DOCX
   (`…ac.NNN.DOCX`) while the Act itself is PDF-only; the first harvest took the notice.
   Since 2026-10-18 they sit in `data/legal/raw/iola1984vic/_information_notices/`, and
   `verify` fails on any indexed DOCX whose opening text is an Information Notice
   (`versions.is_information_notice`). The replacement PDFs need a person's decision to
   fetch from the robots-disallowed file host.
5. **`iola1984vic` has two sections numbered `38I`** in 7 versions — real law: No. 30/2013
   s. 60 and No. 36/2013 s. 83 each inserted one. Since parser version 2 (P9.2) the first in
   document order keeps `38I` and the second is stored as `38I-2`, so both texts are kept.
   Limit: if the first were repealed while the second remained, the second's id would change.
6. **`rttr2021vic`** commences on 29 March 2021 (its reg 3), now in `sources.csv` (P9.3) and
   the version index. Its reg 8 says it expires on 19 June 2021; the index models no
   cessation for any instrument, and no rule reads it.
7. **Licence not yet confirmed in writing** (see above) — still open; a person has to ask.
8. **python-docx dropped smart-tagged words** ("Victoria", "Sale", "Caravan Parks", IOLA
   place names) from `Paragraph.text` until parser version 2 (2026-10-18): e.g. s 4 read
   "the Crown, not only in right of , but…". `extract_sections.paragraph_text` keeps them.
   Bumping `PARSER_VERSION` re-parses rulegen's section cache.

### Sharing the raw files

100+ files per instrument are too large and too churny for git, so `data/legal/` is
gitignored. To share them, put them behind a bucket prefix (`s3://<bucket>/legal-raw/...`)
or a shared drive; `versions.json` verifies anything that arrives by sha256. Confirm the
licence first.

---

## 2. Committed outputs

| File | What | Rebuilt by |
|---|---|---|
| `latch/legal/data/sources.csv` | one row per downloaded file: instrument, version, date, source URL, filename, sha256 | `python -m rulegen acquire` |
| `latch/legal/data/versions.json` | the version index: dates, URLs, sha256, retrieval time | `python -m latch.legal ingest` |
| `latch/legal/data/sections_snapshot.jsonl` | materialised text of the cited sections, so report tests and the evaluation harness need no database | `python -m latch.legal snapshot --sections …` |
