# corpus.md — `corpus/`

**The synthetic lease generator.** Produces labelled leases from the prescribed form,
in three difficulty tiers, across legal eras, with known breaches injected and ground
truth recorded in a manifest. This is where the evaluation's numbers come from.

Suggested bundle: D. Phase 1.

## Boundaries

- **You own:** `corpus/**`, `mk/corpus.mk`, `Dockerfile.corpus`.
- **You read:** `latch.contracts` (field names, enums, canonical format),
  `latch.legal.eras` (`to_era`, era boundaries).
- **You never import `latch.rules`.** The expected outcomes come from an **independent
  oracle** (`oracle.py`). If the generator asked the engine what the answer was, the
  evaluation would measure the engine against itself.
- **Consumers:** `evaluation` (reads `manifest.jsonl` via `corpus.schema`),
  `classifier` (reads `out/clause_bank.jsonl` for synthetic *training* data),
  `privacy` (reads manifest `pii` for its recall test), `extraction` (sample fixtures).

## Files

```
corpus/
  __init__.py
  schema.py            ManifestCase (pydantic) — the corpus↔evaluation contract
  sample.py            draws a case spec (era, dates, rent, period, bond …) from a seed
  oracle.py            independent expected outcomes for each rule
  oracle_params.yaml   fallback constants until rulegen/out/independent_params.yaml exists
  inject.py            breach injectors + clause injectors + PII injection
  clause_bank/*.yaml   additional-term clauses with (category, risk) labels
  fill.py              docxtpl render of the template
  render.py            DOCX → PDF (LibreOffice) → PNG (pdftoppm) ; ground-truth field boxes
  augment.py           scan & photo degradations (OpenCV), seeded
  assemble.py          tier outputs → one uploadable file per case
  generate.py          CLI orchestrator → out/ + manifest.jsonl
  templates/
    form1_2021.docx    current prescribed form with {{ placeholders }} inserted by hand
    pre2021.docx       the pre-29-March-2021 form, same treatment
    TEMPLATES.md       source URL, retrieval date, licence, sha256, edits made
  manifest.jsonl       committed (small); out/ is gitignored
  tests/
```

## Manifest schema (`schema.py`) — stable contract for evaluation

```python
class ExpectedRule(BaseModel):
    outcome: Outcome                     # compliant | breach | not_applicable | insufficient_data | not_assessed
    rule_version: int | None             # the version the engine MUST select

class ManifestClause(BaseModel):
    ordinal: int; text: str; category: ClauseCategory; risk: Risk; bank_id: str | None

class ManifestCase(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    case_id: str                         # "syn-000123-photo"
    base_id: str                         # "syn-000123" (same lease across tiers)
    source: Literal["synthetic", "organic"]
    tier: Literal["clean", "scan", "photo"]
    era: Era
    seed: int
    generator_version: str
    template: str; template_sha256: str
    document: str                        # path relative to corpus/out
    document_sha256: str
    content_type: Literal["application/pdf"]
    truth_fields: dict[FieldName, str | None]      # canonical strings
    truth_timeline: TimelineInput                   # + agreement_date via truth_fields
    field_boxes: dict[FieldName, BBox | None]       # from the clean PDF text layer
    occluded_fields: list[FieldName] = []           # photo tier: covered → expect abstention
    injected: list[dict[str, str]] = []             # {"kind": "rule_breach", "rule_id": …}
    clauses: list[ManifestClause]
    expected_rules: dict[RuleId, ExpectedRule]
    pii: list[str]                                  # fake PII strings placed in the lease
```

Organic (real, consented) leases use the same schema with `source="organic"` in
`data/organic/manifest.jsonl` (gitignored), hand-labelled.

## Sampling (`sample.py`)

Hierarchical seeding so any one case regenerates alone:
`np.random.SeedSequence(root_seed).spawn(n)[i]` → per-case `Generator`.

- **Era**: weights {pre_2021: 0.3, from_2021: 0.5, from_2025: 0.2}; agreement date uniform
  within era, except 15% of cases within ±7 days of an era boundary (effective-dating bugs
  live there).
- **Dates**: start = agreement + U{0..30} days; term 6/12/24 months or periodic (end None).
- **Rent**: weekly log-normal centred ~$520 (clip 250–1500) — calibrate once against the
  DFFH rental report medians and note the source in `TEMPLATES.md`; 10% above the rent
  threshold constant (exercises `not_applicable`).
- **Period**: week 0.55, calendar_month 0.40, fortnight 0.05; printed amount = weekly
  converted **by the oracle's formula** and rounded to cents as a human would print it.
- **Bond**: compliant draws ≤ cap; 10% land in the tolerance band `(cap, cap + tolerance]`
  (must NOT be flagged — this is the false-flag trap); breaches ≥ `cap + tolerance + $1`.
- **Timeline inputs** (notice/increase dates) present on ~40% of cases, some deliberately
  short notice.

## Oracle (`oracle.py`)

A second, deliberately boring implementation of each rule's expected outcome. Its
parameters are read from `rulegen/out/independent_params.yaml` (read-only). That file is
produced by rulegen's **independent** route: a different model family plus the official
guidance pages, never the extraction that feeds the pack. `oracle_params.yaml` is only a
fallback until that file exists.

```yaml
# rulegen/out/independent_params.yaml (shape)
vic.bond.maximum:
  - { version: 1, from: 2021-03-29, to: null, rent_threshold: "900.00", tolerance: "10.00",
      monthly_from_weekly: "weekly * 52 / 12" }
```

Written independently (plain `Decimal`, no shared helpers with `latch/rules`).
`tests/test_oracle_vs_pack.py` checks only that the *dates and version numbers* agree
with the YAML pack (read as data, not imported) — if the values drift, the evaluation
will show it as errors, which is correct.

## Injection (`inject.py`)

- `inject_rule_breach(spec, rule_id, rng)` → mutates the spec to breach exactly one rule,
  records `injected`. One breach per case max (so recall is attributable).
- `inject_clauses(spec, bank, rng)` → 2–6 additional terms from `clause_bank/`, ~30% risky.
  Clause text passed through `eras.to_era(text, spec.era)`.
- `inject_pii(spec, rng)` → Faker(`en_AU`) names for renter/provider/agent, email, phone;
  10% get a DOB line, 5% a passport number. All recorded in `pii`.

## Rendering (`fill.py`, `render.py`)

- `docxtpl` (not raw python-docx) because Word splits `{{ placeholder }}` across runs;
  docxtpl handles that. Placeholders are inserted by hand into the templates once.
- LibreOffice headless, parallel-safe:
  `soffice --headless --norestore -env:UserInstallation=file:///tmp/lo-{worker_id}
  --convert-to pdf --outdir {dir} {docx}` — **one profile dir per worker process**, or
  concurrent runs corrupt each other.
- `pdftoppm -r 200 -png` for rasters.
- Ground-truth boxes: open the clean PDF with `pdfplumber`, find each truth value's
  printed rendering, record normalised bbox → `field_boxes`. (Same idea as
  `extraction/locate.py`, written separately.)
- `Dockerfile.corpus` pins LibreOffice, poppler and **fonts** (fonts change layout and
  therefore boxes and cassette hashes). `make corpus` runs inside it.

## Tiers (`augment.py`, `assemble.py`)

| Tier | Uploaded file | Degradations |
|---|---|---|
| `clean` | the rendered PDF (has a text layer) | none |
| `scan` | image-only PDF of 300 dpi grayscale pages | rotation ±1°, Gaussian noise σ≈4, JPEG q=85 per page |
| `photo` | image-only PDF of per-page JPEGs (what the web client's stitcher produces) | perspective warp ±8° (random corner offsets), rotation ±5°, lighting gradient ×0.6–1.0, placed on a textured background with page edge visible, blur σ 0.5–1.2, JPEG q 40–80; 10% get a "finger" occluder on a corner → `occluded_fields` = truth boxes it overlaps |

Every augmentation takes the case `Generator`; same seed → byte-identical output (test it).

## CLI

```
python -m corpus.generate --n 300 --seed 7 --tiers clean,scan,photo --out corpus/out
python -m corpus.generate --only syn-000123         # regenerate one case
python -m corpus.generate --clause-bank-only        # writes out/clause_bank.jsonl
python -m corpus.stats                              # counts by era/tier/rule/outcome
```

**Budget note for cassette recording** (evaluation records VLM responses once): 900
documents × ~$0.40 ≈ $360. Record a stratified subset (e.g. 60 base cases × 3 tiers ≈ $72)
for the CI gate; tag them `ci_subset: true` in the manifest (add the field) and generate
more only if the numbers need tighter intervals.

## Tests

- Schema: every manifest line validates; `document_sha256` matches the file.
- Determinism: same seed → same bytes for all three tiers.
- Oracle: hand-computed cases incl. tolerance band and threshold; version selection at
  boundaries.
- Balance: `stats` asserts minimum counts per (era × rule × outcome) cell.
- Templates: every placeholder in each template is filled (render with `StrictUndefined`).

## Tasks

- **K1** Templates: obtain both prescribed forms, add placeholders, write `TEMPLATES.md`.
- **K2** `schema.py` (agree it with evaluation — same bundle — then freeze).
- **K3** `sample.py` + `oracle.py` + `oracle_params.yaml` + tests.
- **K4** `clause_bank/` (aim ≥ 150 clauses across categories, both eras) + `inject.py`.
- **K5** `fill.py`, `render.py` (+ ground-truth boxes), `Dockerfile.corpus`.
- **K6** `augment.py`, `assemble.py` + determinism tests.
- **K7** `generate.py` CLI + `stats`; commit `manifest.jsonl` for the CI subset.

## Done when

`make corpus` regenerates identical outputs on two machines; the manifest covers every
(era × rule × outcome) cell; evaluation can run on it.
