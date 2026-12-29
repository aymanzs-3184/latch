# rule_authoring.md — `rulegen/` (generating the rule YAML automatically)

**Goal:** produce `latch/rules/pack/*.yaml` from the legislation itself, with no human
drafting, and verify every value automatically before a rule is enabled.

**Principle:** the language model fills **slots**. It extracts a value plus a verbatim quote
of the text it came from. Code writes the YAML, and code decides whether the value is
trustworthy. This is the architecture rule ("the model is a sensor, not a judge") applied
to rule authoring.

Suggested bundle: B (legal) — it already owns the legal text. Phase 1, **urgent path first**.

## Boundaries

- **You own:** `rulegen/**`, `latch/rules/pack/*.yaml` (generated),
  `latch/rules/tests/golden/generated/*.yaml` (generated), `mk/rulegen.mk`.
- **You read:** `latch.legal` (text, intervals, `versions.json`), `latch.rules.schema`,
  `latch.rules.loader`, `latch.rules.engine` (to run generated golden tests),
  `latch.contracts`.
- **You never touch:** `latch/rules/*.py` (schema, loader, engine are bundle A's). If the
  schema needs a field, write a request file.
- **Consumers:** the engine (loads the pack), `corpus` (reads
  `rulegen/out/independent_params.yaml` for its oracle), `tests/architecture`.

`rulegen/` lives **outside** `latch/`, like `corpus/`. It is an offline build tool, so it
may call models and the network, and none of that ships in the production image.

---

## 1. Source inventory — every legal document the YAML is built from

Checked 30 Sep 2026. Items marked **(verify)** come from secondary sources, and
`rulegen/verify` must confirm them against the instrument itself.

### Tier 1 — primary law (the only place YAML **values** may come from)

| # | Document | Type | `instrument_id` | What the rules need from it | Versions |
|---|---|---|---|---|---|
| 1 | *Residential Tenancies Act 1997* (Vic) | Act (principal) | `rta1997vic` | s 31 bond maximum; s 44 rent increases (notice period, 12-month frequency, prescribed form); s 405–406 bond lodgement / duty to pay bond to the RTBA; s 3 definitions; transitional provisions (which law governs agreements that span a reform) | All authorised versions, **v010 (1 Jul 1998) → v114 (9 Sep 2026)**. DOCX + PDF at `legislation.vic.gov.au/in-force/acts/residential-tenancies-act-1997/<NNN>` |
| 2 | *Residential Tenancies Regulations 2021* (Vic) | Statutory rule (regulations) | `rtr2021vic` | **reg 17 — the weekly-rent threshold above which the bond cap doesn't apply** ($900/wk at present per CAV and Justice Connect); prescribed forms (Form 1 agreement, notice of rent increase) in the Schedules | All versions since commencement |
| 3 | Regulations in force **before 29 March 2021**: *Residential Tenancies Regulations 2019*, and earlier sets (e.g. 2008) **(verify titles and dates** from each instrument's revocation provisions and version history) | Statutory rules | `rtr2019vic`, `rtr2008vic`, … | the pre-2021 prescribed amounts and forms, so pre-2021 leases can be assessed | All versions |
| 4 | *Residential Tenancies (Residential Tenancies Amendment Act 2018) Transitional Regulations 2021* | Statutory rule (transitional) | `rttr2021vic` | which regime applies to agreements made before 29 Mar 2021 but still running; this decides temporal-anchor edge cases | All versions |
| 5 | *Interpretation of Legislation Act 1984* (Vic) | Act (general interpretation) | `iola1984vic` | how periods are counted ("at least 90 days", "within 10 business days": whether the first day counts, what happens when the last day is a holiday). Computation-of-time section **(verify number)** | Versions covering 1998 → now |
| 6 | *Public Holidays Act 1993* (Vic) + gazetted substitute/additional days | Act + Gazette notices | `pha1993vic` | which days are not business days | Current + historical gazettals; cross-check the `holidays` Python library against it |

### Tier 2 — amending instruments (used to **check dates**, not as a source of values)

| # | Document | Type | Why |
|---|---|---|---|
| 7 | *Residential Tenancies Amendment Act 2018* (Vic) | Amending Act | Main reforms commencing **29 Mar 2021 (RTA v098)**; renter / rental provider vocabulary |
| 8 | *Consumer and Planning Legislation Amendment (Housing Statement Reform) Act 2025* (No. 6 of 2025) | Amending Act | Reported to lengthen rent-increase notice from 60 to **90 days** from **25 Nov 2025 (RTA v111)** **(verify** in the s 44 text of v110 vs v111) |
| 9 | Amending Acts behind **v112 (30 Jun 2026), v113 (1 Jul 2026), v114 (9 Sep 2026)**, and reforms reported for **13 Oct 2026** (one source names a *Consumer Legislation Amendment Act 2025*) | Amending Acts | Discover them **automatically** from each version's endnotes (amendment history table) and re-run rulegen when v115 lands |
| 10 | Victoria Government Gazette commencement proclamations | Gazette | An independent source for **commencement dates**. Many amending Acts commence by proclamation, not on assent |
| 11 | Explanatory memoranda / second-reading speeches of 7–9 | Parliamentary materials | Optional: help classify a change as structural vs value-only |

### Tier 3 — official guidance and secondary sources (**cross-check only**, never a value source)

| # | Document | Type | Used for |
|---|---|---|---|
| 12 | Consumer Affairs Victoria renting pages (bond amounts; rent increases) | Government guidance | Current values, plus CAV's published month-from-weekly method (which the bond template pins) |
| 13 | Residential Tenancies Bond Authority (RTBA) guidance | Government guidance | Bond lodgement period |
| 14 | Justice Connect *Homeless Law in Practice*; Tenants Victoria | Legal-practice / community legal guides | Current values **with section and regulation numbers**. The best automated cross-check because they cite provisions |
| 15 | AustLII consolidated Act and Regulations + historical notes | Independent legal database | A **second copy of the same text**, to catch parsing errors |
| 16 | VCAT decisions (AustLII) | Case law | Out of MVP scope; interpretation of edge cases later |

**Explicitly out of scope** (listed by the Victorian government as renting law, but they
don't govern these four rules): *Rooming House Operators Act 2016*, the rooming-house /
caravan-park / Specialist Disability Accommodation regulations, *Estate Agents Act 1980*,
*Australian Consumer Law and Fair Trading Act 2012*, *Owners Corporations Act 2006*,
*Building Act 1993*, *VCAT Act 1998*, *Public Health and Wellbeing Act 2008*. The RTA also
has Parts for rooming houses, caravan parks and SDA. `targets.yaml` excludes those Parts, so
a parallel provision (e.g. another "notice of rent increase" section in a different Part)
isn't picked up by mistake.

### Per-rule source map (`rulegen/targets.yaml`)

```yaml
vic.bond.maximum:
  seeds:
    - { act_id: rta1997vic, section_id: "31" }
    - { act_id: rtr2021vic, section_id: "17" }
  keywords: ["bond", "prescribed amount", "one month", "rent"]
  follow_refs: 2                     # follow "the prescribed amount" into the Regulations
  exclude_parts: ["rooming house", "caravan park", "site agreement", "SDA"]
  params:
    rent_threshold: { unit: AUD_per_week, required: true }
    cap_months:     { unit: months, required: true }
  template: templates/vic.bond.maximum.yaml.j2
  secondary: [cav_bond, justice_connect_bond]

vic.rent_increase.notice_period:
  seeds: [{ act_id: rta1997vic, section_id: "44" }]
  keywords: ["notice", "increase", "rent", "days"]
  params: { min_notice_days: { unit: days, required: true } }
  secondary: [cav_rent_increase, justice_connect_rent]

vic.rent_increase.frequency:
  seeds: [{ act_id: rta1997vic, section_id: "44" }]
  params: { min_months_between: { unit: months, required: true } }

vic.bond.lodgement:
  seeds: [{ act_id: rta1997vic, section_id: "405" }, { act_id: rta1997vic, section_id: "406" }]
  keywords: ["Authority", "lodge", "business days", "bond"]
  params: { lodge_within_business_days: { unit: business_days, required: true } }
  secondary: [rtba_lodgement, justice_connect_bond]

_interpretation:                     # shared by every rule; pinned into the templates
  seeds: [{ act_id: iola1984vic, section_id: "44" }]   # (verify number)
```

Section numbers are **seeds**, not truth. Provisions get renumbered, so `discover.py`
re-finds them in every version (§3, stage 3).

---

## 2. Which technology — and why not RAG as the main tool

| Option | Verdict | Why |
|---|---|---|
| **RAG** (embed chunks, retrieve top-k, generate) | Only for *discovery* | RAG is built for open questions over unknown text. Its failure is silent: a missed chunk gives a confident wrong answer. We know exactly which provisions matter, so we give the model the **exact** text of the exact version instead of letting a retriever pick. |
| Fine-tuning a model | No | No training data, and nothing to gain for ~4 rules. |
| Pattern NLP (spaCy rules, regex) as the extractor | As a **verifier** only | Brittle across 28 years of drafting styles, but excellent for checking that "90" appears in the quote. |
| Rules-as-code languages (Catala, OpenFisca, Blawx) | No | They are formats for writing law as code, not extractors. Something still has to translate the text. Our YAML already is a small rules-as-code format. |
| **Deterministic parse + diff → targeted LLM slot-filling with verbatim quotes → code compiles YAML → layered automatic checks** | **Use this** | Code handles everything it can do exactly (versions, dates, diffs, YAML). The model does the one thing only it can do (read legal prose for a value), and every claim it makes is checked against the text. |

Tools:

| Job | Tool | Notes |
|---|---|---|
| Download | `httpx` + `selectolax`/`beautifulsoup4` | Scrape each version page for its DOCX link; don't construct filenames (the current file is `97-109a114.docx`). Throttle to 1 req/s, identify yourself in the User-Agent, respect robots.txt |
| Parse DOCX | `latch.legal.extract_sections` (python-docx) | Already planned in `legal.md` |
| Parse PDF (fallback) | **Docling** (IBM, open source) or `pdfplumber` | Only when a version has no DOCX |
| Diff | `hashlib` + `difflib` | `section_intervals` gives change points; `difflib.unified_diff` shows what changed |
| Similarity (renumbering) | `difflib.SequenceMatcher` or TF-IDF cosine (`scikit-learn`) | Re-finds a seed section that moved |
| Primary extraction | **Claude API with structured outputs** (Pydantic schema) | Or `instructor` on top of the SDK |
| Independent extraction | **Google LangExtract** (Apache-2.0) with Gemini or OpenAI | Grounds every extraction to character offsets in the source; a different model family from the primary |
| Templates | `jinja2` | One template per rule shape |
| Schema / lint | `pydantic` (`RuleSpec`), `yamllint` | |
| Formal checks | `hypothesis`; optionally `z3-solver` | Interval coverage/overlap, monotonicity |
| Entailment judge | Third model, or `cross-encoder/nli-deberta-v3-base` | "Does this quote support this value?" |
| Number words | `word2number` or a 60-line map | "sixty" → 60, "ten business days" → 10 |

---

## 3. Pipeline

```
 sources.yaml ─► 1 ACQUIRE ─► 2 PARSE ─► 3 DISCOVER ─► 4 INTERVALS ─► 5 EXTRACT ×2 routes ─► 6 COMPILE ─► 7 VERIFY ─► pack/*.yaml
 (Tier 1–3)     DOCX/PDF/HTML  sections    targets per     change points   A: Claude, 3 samples     jinja → YAML   14 checks   + evidence/*.json
                + sha256       per version version         per rule        B: LangExtract(other     + golden cases             + report.md
                                                                           model) + Tier-3 pages
```

Everything is cached and content-addressed, so a re-run with no new versions is instant
and **byte-identical** (V13).

### Stage 1 — acquire (`acquire.py`)

```python
@dataclass(frozen=True)
class Source:
    instrument_id: str          # rta1997vic
    kind: Literal["act", "regulation", "gazette", "guidance", "secondary", "austlii"]
    index_url: str              # version-list page
    tier: Literal[1, 2, 3]

def acquire(src: Source, out: Path) -> list[FetchedVersion]:
    """Fetch the version list, then each version's DOCX (PDF fallback). Write
    out/<instrument_id>/vNNN.docx and a row in latch/legal/data/sources.csv. Skip files
    whose sha256 is already recorded. Tier-3 pages: save HTML snapshot + fetch date + sha."""
```

The first run downloads roughly 115 Act versions plus the regulation sets. After that, only
new versions.

### Stage 2 — parse

Reuse `latch.legal ingest --offline` (it loads `act_sections` / `section_intervals` for
every instrument). `rulegen` reads through `latch.legal.store`, or through a JSONL export
(`python -m latch.legal export --out rulegen/out/sections/`) if the DB isn't up.

### Stage 3 — discover targets (`discover.py`)

For each rule and each instrument version:
1. Take the seed sections that exist in this version.
2. **Renumbering / repeal:** if a seed is missing, find the most similar section in this
   version (`SequenceMatcher.ratio() ≥ 0.6` on normalised text, same Part). Record the
   mapping; if nothing matches, mark the rule `no_source` for this period.
3. **Cross-references:** regex `(?:section|s\.?|regulation|reg\.?)\s*(\d+[A-Z]*)` plus
   "the prescribed amount" / "prescribed form" → pull the referenced provision, up to
   `follow_refs` hops. This is how reg 17's threshold is found from s 31.
4. **Keyword sweep:** sections outside `exclude_parts` containing ≥ 2 keywords that aren't
   already targets are listed as `unexpected_candidates` in the report. They aren't
   extracted, but a non-empty list blocks `machine_verified` for that rule (the source set
   may be incomplete).

Output: `out/targets/<rule_id>.json` — per version, the list of `(act_id, section_id, text_sha)`.

### Stage 4 — intervals (`intervals.py`)

A rule's text changes exactly when the tuple of its target sections' `text_sha` changes.
Walk versions of **all** instruments merged by date. Each time the tuple changes, close the
interval and open a new one, recording the instrument version that caused it (→ YAML
`boundary`). Result: typically 2–6 candidate intervals per rule, not 115.

### Stage 5 — extract, two independent routes (`extract_a.py`, `extract_b.py`, `secondary.py`)

Shared schema (`schema.py`):

```python
class Quote(BaseModel):
    act_id: str; section_id: str; version_no: int
    text: str = Field(max_length=400)          # must be VERBATIM from the supplied section text

class ParamValue(BaseModel):
    name: str                                  # from targets.yaml params
    value: str | None                          # "900.00", "90", "12", "10"; None if not stated here
    unit: Literal["AUD_per_week", "days", "months", "business_days"]
    quote: Quote | None
    defined_by_reference: str | None = None    # e.g. "the prescribed amount" → follow into regs

class RuleExtraction(BaseModel):
    rule_id: str
    interval_id: str
    params: list[ParamValue]
    rule_applies: bool                         # does this text impose this rule at all?
    structural_change: bool                    # new exception/condition vs the template's shape?
    structural_quotes: list[Quote] = []
```

**Route A — Claude** (`extract_a.py`): for each interval, send *only* that interval's
target-section texts, each labelled `[act_id s section_id vNNN]`, and the template's plain
description ("Bond may not exceed N months' rent unless weekly rent exceeds a threshold").
Instructions:
- copy quotes character-for-character;
- never compute or convert;
- if a value is set by another instrument, fill `defined_by_reference` and leave `value` null;
- set `structural_change=true` if the text adds a condition the description lacks.

Three samples (temperature ≈ 0.3) with majority vote; responses cached by
`sha256(model, prompt_version, input texts, sample_ix)`, the same cassette idea as
extraction.

**Route B — a different model family** (`extract_b.py`): LangExtract (Gemini or OpenAI),
with a **differently worded** prompt and its own few-shot examples. Its character-offset
grounding is recorded. Different vendor, different prompt, same schema: agreement between
A and B is real evidence, not an echo.

**Route C — secondary sources** (`secondary.py`): the current interval only. Extract the
same params from the Tier-3 snapshots (CAV, RTBA, Justice Connect) using route B's model.

Outputs:
- `out/extract/{a,b,c}/<rule>/<interval>.json`
- `out/independent_params.yaml` — built from B + C only. The **corpus oracle** reads this
  file, so the evaluation compares the engine (fed by A) against an answer key that never
  saw A.

**Urgent shortcut:** if there's no time to wire the API, run route A as a Claude Code
session. Point it at `out/targets/*.json` and the section texts, and have it write
`out/extract/a/**.json` against the schema. Every check in §5 runs exactly the same on the
output. Route B still needs its own model, or the checks lose their independence.

### Stage 6 — compile (`compile.py`)

```python
def compile_rule(rule_id: str, intervals: list[Interval], a: Extractions, checks: CheckResults) -> list[Path]:
    merged = merge_equal_params(intervals, a)       # text changed but values didn't → one rule version
    for version, iv in enumerate(merged, start=1):
        ctx = {
          "id": rule_id, "version": version,
          "effective_from": iv.start,                # from versions.json ONLY — never from a model
          "effective_to": iv.end,                    # exclusive; None for the open interval
          "act_version": rta_version_on(iv.start),
          "boundary": iv.boundary,                   # {act_id, version_no} that opened it
          "constants": {p.name: {"value": p.value, "status": checks.status(p), "source": p.quote_ref}
                        for p in a.params(iv)},
          "citation": checks.citation(iv),
          "enabled": checks.all_passed(iv) and not a.structural_change(iv) and a.rule_applies(iv),
          "evidence": f"rulegen/out/evidence/{rule_id}.v{version}.json",
          "generated_by": build_id(),
        }
        write(render(TEMPLATES[rule_id], ctx))       # jinja2 → YAML
        write_golden(rule_id, version, iv, ctx)      # ±1 day at each boundary, ±0.01 / ±1 around each threshold
```

- The template holds the rule's **shape**: inputs, `compute`, `breach_when`, `tolerance`,
  `compute_note`, `rounding`, the 52/12 method. Templates are written once (by a Claude
  Code session, from the current law) and reviewed in a PR like code.
- Periods where `rule_applies == false`, or where no source exists, produce **no** file, so
  leases then get `NOT_ASSESSED / no_version_in_force`.
- The evidence JSON holds, for every value: the quote, both routes' values, the secondary
  value, and each check's pass/fail. `evidence_sha256` goes in the YAML.

---

## 4. Verification stack (`rulegen/verify/`)

Every check is code, runs in CI (`make rulegen-verify`, offline from cassettes), and writes
its result into the evidence file.

| # | Check | Tool | Catches | On failure |
|---|---|---|---|---|
| V1 | Schema + loader | `RuleSpec`, `load_pack(env="prod")`, `yamllint` | malformed YAML, bad expressions, overlapping versions | build fails |
| V2 | **Quote is verbatim** in that exact version's stored text (after NFKC + whitespace normalisation) | `str.find`; LangExtract `char_interval` for route B | invented or paraphrased text | value → PENDING |
| V3 | **Value appears inside its quote** (digits or number words; "$900" ↔ "900.00") | regex + `word2number` | right quote, wrong number | PENDING |
| V4 | Self-consistency: 3/3 route-A samples agree | majority | unstable reading | PENDING |
| V5 | **Cross-model:** route A == route B for every value | equality | one model's misreading | PENDING |
| V6 | **Cross-source:** current interval == route C (CAV / RTBA / Justice Connect) | equality | misread law, or a stale corpus (e.g. missed v115) | PENDING + report |
| V7 | **Text copy:** legislation.vic.gov.au text == AustLII text for each quoted section (current version, and historical where AustLII has it) | normalised string compare | our DOCX parser dropping or merging text | build fails |
| V8 | **Dates:** every `effective_from` / `effective_to` equals a `versions.json` commencement date; where a Gazette proclamation or amending Act is found, the dates agree | set membership | wrong boundary | build fails |
| V9 | **Change coherence:** a value change needs a text change in its quoted section at that boundary; a text change with the same values is recorded as "no value change" | intervals × values | a model "changing" a value on unchanged text, or missing a real change | PENDING |
| V10 | **Entailment judge:** a third model / NLI cross-encoder is asked whether the quote supports the claim "min notice = 90 days" | NLI model | quote exists but doesn't mean that (e.g. a different agreement type) | PENDING |
| V11 | **Formal properties** of the compiled pack: per rule, intervals don't overlap and are sorted; breach is monotonic in the amount; missing input never breaches | `hypothesis`; optional `z3-solver` | template or boundary bugs | build fails |
| V12 | **Generated golden tests** (±1 day around every boundary, ±1 unit around every threshold) run against the real engine | `pytest` | engine/template disagree with extracted values | build fails |
| V13 | **Reproducibility:** re-run from cassettes → byte-identical pack | `git diff --exit-code` | non-determinism | build fails |
| V14 | **Mutation test:** mutate each value (90→60, 900→901, a date +1 day) → at least one of V12, the evaluation oracle or V6 must fail | small custom mutator (or `mutmut`) | checks that don't actually bite | build fails |
| V15 | **Differential oracle:** `make eval` runs the engine (fed by route A) against the corpus oracle (fed by B + C) | evaluation harness | end-to-end disagreement | eval gate fails |

**Status assignment:**
- **`machine_verified`, `enabled: true`:** V1–V14 pass for every value in the interval
  (V15 gates the PR separately), no `unexpected_candidates`, and no `structural_change`.
- **`PENDING_LEGAL_REVIEW`, `enabled: false`:** anything else. The rule is still evaluated
  in evaluation mode and listed in `docs/LEGAL_REVIEW.md` (generated), with the failing
  check.
- **`certified`:** never set by rulegen. Reserved for a future human sign-off
  (`settings.rules.require_certified` switches it back on as a requirement).

**What the checks cannot prove.** They show that each value is what the text says, that two
independent model families and the official guidance agree, and that the dates are real
commencement dates. They cannot settle *interpretive* choices that no document states
outright, such as the monthly-from-weekly method or rounding. Those are pinned in the
templates, recorded in `compute_note`, and labelled in the report: "Automatically checked
against the legislation; not reviewed by a lawyer."

---

## 5. Layout

```
rulegen/
  __init__.py  __main__.py            python -m rulegen {acquire|discover|intervals|extract|compile|verify|all}
  sources.yaml                        §1 inventory: ids, tiers, URLs
  targets.yaml                        §1 per-rule source map
  schema.py                           Quote, ParamValue, RuleExtraction
  acquire.py  discover.py  intervals.py
  extract_a.py  extract_b.py  secondary.py
  prompts/{route_a_v1.md, route_b_v1.md, secondary_v1.md}   immutable once used (hash registry)
  cassettes/                          committed model responses (tiny JSON)
  templates/*.yaml.j2                 rule shapes
  compile.py
  verify/{grounding.py, values.py, consensus.py, secondary.py, text_copies.py,
          dates.py, coherence.py, entailment.py, formal.py, golden.py, mutate.py}
  report.py                           → out/report.md (per rule × interval: values, quotes, check grid)
  out/                                gitignored, except evidence/ and independent_params.yaml
  tests/
```

`pyproject.toml` group (add it in Phase 0):
`rulegen = ["anthropic", "langextract", "jinja2", "yamllint", "selectolax", "word2number", "z3-solver", "docling"]`.

---

## 6. Tasks — urgent path first

| Task | What | Unblocks |
|---|---|---|
| **RG1** | `sources.yaml`, `acquire.py`; download RTA (all versions), RR 2021 + predecessors, transitional regs, ILA | everything |
| **RG2** | `latch.legal` ingest/derive for all instruments (legal tasks L3–L5); `export` command | RG3 |
| **RG3** | `targets.yaml`, `discover.py` (renumbering, refs, keyword sweep), `intervals.py` | RG4 |
| **RG4** | `schema.py`, `extract_a.py` + prompt + cassettes (or the Claude Code shortcut) | RG6 |
| **RG5** | 4 templates, `compile.py`, golden generation → first pack, `enabled: false` everywhere | engine + eval can run |
| **RG6** | Verify V1–V5, V8, V11–V13 → first `machine_verified` rules | **usable MVP** |
| **RG7** | `extract_b.py` (LangExtract), `secondary.py`, `independent_params.yaml` → corpus oracle; V6, V15 | independent evaluation |
| **RG8** | V7 (AustLII copy), V9, V10, V14 | full stack |
| **RG9** | `report.md` + generated `docs/LEGAL_REVIEW.md`; CI job `rulegen-verify`; re-run trigger when a new Act version appears | maintenance |

RG1–RG6 is the urgent path, roughly 3–4 focused days for one person with Claude Code.
Model cost is small: a handful of intervals × 4 rules × 3 samples × a few thousand tokens.

## Done when

`python -m rulegen all` produces a pack that loads with `env=prod`. Every enabled value has
an evidence file with passing V1–V14. `make eval` passes with the oracle built from
`independent_params.yaml`. Re-running rulegen gives no diff.
