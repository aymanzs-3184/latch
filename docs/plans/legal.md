# legal.md — `latch/legal/`

**The temporal legal corpus.** A versioned index of the *Residential Tenancies Act
1997* (Vic) with section-level validity intervals, a resolver that answers "what did
section X say on date D", the era/vocabulary table other folders import, and the
legal reviewer's worklist.

Suggested bundle: B. Phase 1.

## Boundaries

- **You own:** `latch/legal/**`, `latch/db/models/legal.py`,
  `latch/db/migrations/versions/legal/`, `latch/config/legal.py`, `mk/legal.mk`,
  `docs/DATA.md`, `docs/LEGAL_REVIEW.md`.
- **You read:** `latch.contracts`, `latch.config`, `latch.db.session`,
  `latch.rules.worklist` (via subprocess/CLI output only — not an import).
- **Port you implement:** `CitationResolver` (`build_citation_resolver`).
- **Others import from you (stable API — see `eras.py`):** `classifier`, `corpus`,
  `retrieval`, `report`. Treat `eras.py`'s public names as a contract: additive only.
- **Consumers of your data:** `tests/architecture/test_rule_dates_match_act_versions.py`
  reads `latch/legal/data/versions.json`.

## Files

```
latch/legal/
  __init__.py            build_citation_resolver(s)
  __main__.py            CLI: ingest | derive | changed | worklist | verify
  eras.py                ERA table + vocabulary map  ← do this FIRST (others import it)
  versions.py            discover + download + verify the version index
  extract_sections.py    DOCX → [SectionRecord]
  normalise.py           text normalisation used for hashing
  diff.py                versions × sections → section_intervals
  store.py               DB writes/reads for the three tables
  citations.py           SqlCitationResolver, FileCitationResolver
  worklist.py            generates docs/LEGAL_REVIEW.md between markers
  data/
    sources.csv          committed: version_no, effective_from, source_url, filename (input to ingest)
    versions.json        committed: the full version index incl. sha256 (output of ingest)
    sections_snapshot.jsonl  committed: materialised text of the sections the rules cite
  tests/
    fixtures/            tiny synthetic DOCX files built in-test with python-docx
```

`data/legal/raw/` (downloaded DOCX files) is gitignored; `versions.json` records each
file's sha256 so anyone can re-download and verify.

## Where the Act versions go (1997 → now)

This is the drop-in point for every instrument's consolidated versions: the Act, the
Regulations and the Interpretation of Legislation Act. They get there either by hand or
through `versions.py` / `rulegen/acquire.py`. The full inventory of instruments and why
each one is needed is in `rule_authoring.md` §1.

```
data/legal/raw/                     ← gitignored; the DOCX files themselves
  rta1997vic/                       Residential Tenancies Act 1997
    v010.docx                       earliest authorised version online: 010, in force 1 July 1998
    …
    v098.docx                       29 March 2021 reforms
    v111.docx                       25 November 2025 (90-day rent-increase notice)
    v114.docx                       9 September 2026 (current as of 30 Sep 2026)
  rtr2021vic/                       Residential Tenancies Regulations 2021 (all versions)
  rtr2019vic/  rtr2008vic/ …        the regulations in force before 2021 (confirm exact titles/dates)
  iola1984vic/                      Interpretation of Legislation Act 1984 (time computation)
latch/legal/data/sources.csv        ← COMMITTED; one row per file
```

`sources.csv` columns. The "in force from" date comes from the legislation site's version
list, **not** guessed from the file:

```csv
instrument_id,kind,version_no,effective_from,source_url,filename,notes
rta1997vic,act,98,2021-03-29,https://www.legislation.vic.gov.au/in-force/acts/residential-tenancies-act-1997/098,rta1997vic/v098.docx,RTA Amendment Act 2018 commencement
rtr2021vic,regulation,1,2021-03-29,<url>,rtr2021vic/v001.docx,
```

`act_id` in every table equals `instrument_id`, so regulations are stored, diffed and
cited exactly like the Act. `SectionId` for a regulation is its regulation number
(`"17"`), and `Citation.act_id` says which instrument it is.

Then:

```
python -m latch.legal ingest --offline            # all instruments in sources.csv; no network
python -m latch.legal verify                      # per instrument: contiguous from first available version,
                                                  # increasing dates, v098 = 2021-03-29, v111 = 2025-11-25
python -m latch.legal derive                      # section_intervals for every instrument
```

`ingest --offline` hashes each file, writes `latch/legal/data/versions.json` (committed:
instrument, version, dates, URL, sha256), loads `act_versions` and `act_sections`, and fails
loudly on a missing file, a sha mismatch with an existing index entry, or a gap in version
numbers. Numbering must be contiguous **from the first version available online** (010 for
the Act), not from 001.

The architecture doc says 113 versions. As of 30 Sep 2026 the site lists **114** (v112
30 Jun 2026, v113 1 Jul 2026, v114 9 Sep 2026), and more reforms are reported for
13 Oct 2026. Nothing may hard-code a version count.

**Sharing the raw files across the team.** 100+ DOCX files per instrument are too large and too churny
for git. Put them in a shared bucket prefix (`s3://<bucket>/legal-raw/rta1997vic/`) or a
shared drive. `make legal-pull` syncs them into `data/legal/raw/`, and `versions.json`
verifies them by sha256. Record the licence of the legislation text in `docs/DATA.md`
before redistributing even internally.

**Scope.** Ingest **every** available version (from v010 for the Act), not just from v098. Parsing is cheap, and it
makes the "section unchanged since 1998 = one row" property real. It also gives the
legal-review person the pre-2021 text they need to write pre-2021 rule versions
(`materialise_from_version` defaults to 1 in `config/legal.py`).

### How this feeds the Timeline and the rule engine

The engine **never reads the Act at runtime**. Rules are YAML files, generated offline by
`rulegen/` (see `rule_authoring.md`) from the data this folder produces:

| Corpus output | Used by | For |
|---|---|---|
| `versions.json` (dates per version) | `tests/architecture/test_rule_dates_match_act_versions.py`, `rulegen/compile.py` | every rule version's `effective_from`/`effective_to` must equal a real commencement date |
| `python -m latch.legal changed --version N` / `section_intervals` | `rulegen/targets.py` → `latch/rules/pack/*.yaml` | which sections changed at each boundary → which rules need a new version file |
| `section_intervals` + `citations.py` | `report` | quoting the section text **in force on the rule's anchor date** (a 2019 lease sees 2019 law) |
| `eras.py` boundaries | `Timeline` → `era_for(agreement_date)`; classifier, corpus, report vocabulary | tenant/landlord vs renter/rental provider |

The rule-version workflow (detecting changed sections, extracting values, compiling YAML
and verifying it) is automated in `rulegen/`. This folder's job is to make the text for any
(instrument, section, date) available and trustworthy. That is why a second copy of the
text (AustLII) is compared against the primary copy in `rulegen/verify/text_copies.py`.

## `eras.py` — public API (fixed; implement in week 1)

```python
from datetime import date
from latch.contracts.types import Era

ERA_STARTS: Final[tuple[tuple[date, Era, int | None], ...]] = (
    (date.min,            Era.PRE_2021, None),
    (date(2021, 3, 29),   Era.FROM_2021, 98),
    (date(2025, 11, 25),  Era.FROM_2025, 111),
)

def era_for(d: date) -> Era: ...

# modern term -> legacy terms (lower-case). CONFIRM WITH LEGAL REVIEW.
MODERN_TO_LEGACY: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType({
    "renter": ("tenant",),
    "rental provider": ("landlord",),
    "residential rental agreement": ("tenancy agreement", "residential tenancy agreement"),
    "rented premises": ("rented premises",),
})

def expand_terms(text: str) -> set[str]:
    """All vocabulary variants of the terms appearing in text (for query expansion)."""

def to_era(text: str, era: Era) -> str:
    """Rewrite vocabulary into the given era, preserving case ('Landlord' ↔ 'Rental provider').
    Longest-match-first, word-boundary regex. Used by corpus (generation) and classifier
    (augmentation)."""

def term(key: Literal["renter", "rental_provider", "agreement"], era: Era) -> str:
    """Display word for the report: term('renter', Era.PRE_2021) == 'tenant'."""
```

## Version index (`versions.py`)

Source: the Victorian Legislation website's version history for the Act
(114 consolidated versions as of 30 Sep 2026; the count grows — never hard-code it).

- `discover()` (network, `@pytest.mark.network` only): fetch the version list page(s),
  parse version number, "in force from" date, and the DOCX download link. **Before
  coding, open the site manually and record the URL pattern in `docs/DATA.md`** —
  don't guess it. Throttle to 1 request/second, set a descriptive User-Agent, honour
  `robots.txt`, cache everything under `data/legal/raw/`.
- `download(version)` → saves DOCX, returns sha256.
- `write_index(versions)` → `data/versions.json` sorted by `version_no`:
  ```json
  {"act_id": "rta1997vic", "version_no": 98, "effective_from": "2021-03-29",
   "effective_to": "2021-…", "source_url": "…", "docx_url": "…",
   "sha256": "…", "retrieved_at": "2026-…Z"}
  ```
  `effective_to` = next version's `effective_from` (exclusive); last is `null`.
- `verify(index)` (no network): numbering contiguous 1..N, dates strictly increasing,
  `effective_to[n] == effective_from[n+1]`, v098 starts 2021-03-29 and v111 starts
  2025-11-25 (the two dates the architecture relies on — if the site disagrees, stop and
  raise it with the team; the rules depend on it).

## Section extraction (`extract_sections.py`)

```python
@dataclass(frozen=True)
class SectionRecord:
    section_id: str        # "31", "44A", "91ZZA"
    heading: str
    body: str              # subsections kept, one per line, "(1) …"

def extract_sections(docx_path: Path) -> list[SectionRecord]: ...
```

1. Iterate `document.paragraphs` in order. Identify section headings by **paragraph
   style name** first (inspect a real DOCX and record the style names in `docs/DATA.md`),
   falling back to regex `^(\d+[A-Z]{0,4})\s{1,3}(\S.+)$` when style is absent.
2. Skip: Part/Division headings (track them only for context), the table of provisions
   at the start, and the **endnotes** (amendment history) at the end — stop at the
   endnotes heading.
3. Drop history/margin annotations (e.g. lines like "S. 31 amended by No. …") from
   `body`: they change whenever *any* amendment touches the section and would create
   spurious intervals.
4. A section whose body is only "Repealed" / "* * * * *" is treated as absent.
5. Tables inside sections: flatten row-wise with ` | ` separators.

## Normalisation for hashing (`normalise.py`)

`text_sha = sha256(normalise(heading) + "\n" + normalise(body))` where `normalise`:
NFKC; unify quotes/dashes; collapse runs of whitespace to one space per line; strip
trailing spaces; remove footnote reference markers. **Formatting-only changes must not
create a new interval** — test this explicitly (same text, different run formatting →
same sha).

## Intervals (`diff.py`)

```python
@dataclass
class Interval:
    section_id: str; text_sha: str
    valid_from: date; valid_to: date | None      # exclusive
    first_ver: int; last_ver: int

def build_intervals(versions: Sequence[VersionMeta],
                    shas: Mapping[int, Mapping[str, str]]) -> list[Interval]:
    open_: dict[str, Interval] = {}
    out: list[Interval] = []
    for v in sorted(versions, key=lambda v: v.version_no):
        present = shas[v.version_no]
        for sid, sha in present.items():
            cur = open_.get(sid)
            if cur is not None and cur.text_sha == sha:
                cur.last_ver = v.version_no
                continue
            if cur is not None:
                cur.valid_to = v.effective_from; out.append(cur)
            open_[sid] = Interval(sid, sha, v.effective_from, None, v.version_no, v.version_no)
        for sid in list(open_.keys() - present.keys()):      # removed / repealed
            cur = open_.pop(sid); cur.valid_to = v.effective_from; out.append(cur)
    out.extend(open_.values())
    return sorted(out, key=lambda i: (i.section_id, i.valid_from))
```

Scope: this plan ingests from v001 (see "Where the Act versions go"), which is broader
than the architecture doc's v098-forward scope. If time runs short, `--from 98` still
works. In that case an interval starting at v098 means "unchanged since *at least*
2021-03-29", not "since 1998"; record which scope you used in `docs/DATA.md`.

Property tests (hypothesis over random version histories):
- intervals for one section never overlap and are sorted;
- for every version date, looking a section up via intervals returns the same sha as
  the per-version table;
- a section unchanged across all versions yields exactly one interval with `valid_to=None`.

## Store + CLI

```
python -m latch.legal ingest  [--from 98] [--offline]   # download (unless offline), extract, load act_versions + act_sections
python -m latch.legal derive                            # recompute section_intervals (TRUNCATE + INSERT in one txn)
python -m latch.legal changed --version 111             # sections whose sha changed at that version
python -m latch.legal verify                            # versions.json checks + DB/index agreement
python -m latch.legal worklist                          # regenerate docs/LEGAL_REVIEW.md
python -m latch.legal snapshot --sections 31,44,…       # write data/sections_snapshot.jsonl
```

`make legal-ingest`, `make legal-derive`, … in `mk/legal.mk`.

## Citations (`citations.py`)

```sql
SELECT s.section_id, s.heading, s.body, i.first_ver AS version_no,
       i.valid_from, i.valid_to, i.text_sha
FROM section_intervals i
JOIN act_sections s ON s.act_id = i.act_id AND s.section_id = i.section_id
                   AND s.version_no = i.first_ver
WHERE i.act_id = :act AND i.section_id = :sid
  AND i.valid_from <= :on AND (i.valid_to IS NULL OR :on < i.valid_to);
```

- `SqlCitationResolver.resolve(citation, on)`: `None` if `citation.section_id is None`;
  otherwise the row above as `SectionText`. Resolves pending citations too — the report
  decides how to label them. Cache results in an LRU keyed by `(sid, on)`.
- `FileCitationResolver(path)`: same semantics from `sections_snapshot.jsonl` — used by
  report tests and the evaluation harness so neither needs a populated DB.
- `on` is the rule's **anchor date** (the report passes it), so a 2019 lease is quoted
  the law in force in 2019 — or told honestly that the text isn't materialised
  (return `None` → report says "text not available for that date").

## Worklist and provenance

`docs/LEGAL_REVIEW.md` — hand-written intro, then a generated block:

```markdown
<!-- BEGIN GENERATED: python -m latch.legal worklist -->
## Pending rule values
| Rule | Version | Item | Provisional value | File |
…(from `python -m latch.rules.worklist`)
## Sections changed at the latest version (111)
| Section | Heading | Cited by rules? |
…
<!-- END GENERATED -->
```

`docs/DATA.md` — one entry per dataset: source URL pattern, retrieval date, licence
(check the Victorian legislation site's licence terms and record them), sha256s,
transformations applied, known gaps (e.g. "text from v098 only").

## Tasks

- **L1** `eras.py` + tests (case-preserving `to_era`, `expand_terms`, boundary dates).
  **Merge this first** — three other folders import it.
- **L2** `versions.py` (`discover`/`download` behind `network` marker; `verify` offline)
  + committed `data/versions.json`.
- **L3** `extract_sections.py` + `normalise.py` with in-test DOCX fixtures (headings via
  style and via regex fallback, endnotes skipped, history notes dropped, repealed sections).
- **L4** `diff.py` + property tests.
- **L5** `store.py`, migration (`make migration SCOPE=legal MSG=…`), CLI `ingest/derive/changed/verify`.
- **L6** `citations.py` (SQL + file) + `build_citation_resolver`; snapshot command.
- **L7** `worklist.py`; seed `docs/DATA.md` and `docs/LEGAL_REVIEW.md`.

## Done when

`make test-legal` green; `python -m latch.legal verify` green; a DB populated from v098
answers `resolve(s31, 2024-03-01)`; `docs/LEGAL_REVIEW.md` is generated, not typed.
