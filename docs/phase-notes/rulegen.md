# phase-notes/rulegen.md — handover

`rulegen/` generates `latch/rules/pack/*.yaml` from the legislation and verifies every value
before a rule may be enabled. Spec: `docs/plans/rule_authoring.md`. (Phase 2 should have written
this file and did not; it covers Phases 2 and 4.)

## Current state (2026-10-17)

**4 rules, 15 versions, 13 enabled** (`machine_verified`, D21; D19 sign-offs still apply to the
current bond versions). Only `vic.bond.maximum` v1 and v2 are off (V5). The per-version table is
in the 2026-10-17 section below; the 2026-10-03 snapshot that follows is kept for history.

## State on 2026-10-03 (historical)

- **4 rules, 2 versions each (8 in all)**, every value quoted, grounded and dated from `versions.json`.
- **All 8 versions are `PENDING_LEGAL_REVIEW` / `enabled: false`** — by design, not by bug: every
  evidence file records V1–V14, and the ones still short of `passed` are exactly the inputs that
  do not exist yet (table below). `TestTheEnablePathWorks` proves a fully checked rule does enable.
- `python -m rulegen all` is byte-identical across runs (V13), and `verify --pack-only` (the
  CI-safe subset) exits 0.

| check | state | what flips it |
|---|---|---|
| V1, V2, V3, V8, V11, V13 | passed | — |
| V9 change coherence | passed (n/a on first versions) | — |
| V12 golden cases | passed; **inconclusive for bond lodgement** | I-001 (`Timeline.bond_lodged_date`) |
| V14 mutation | 25/27 killed; the 2 bond-lodgement value mutants are inconclusive | I-001 — with it applied (scratch copy) **27/27 are killed** |
| V4 self-consistency | inconclusive (session route = 1 sample) | `ANTHROPIC_API_KEY`, `rulegen all --mode api` (I-012) |
| V5 cross-model | **✓ 7/8 versions** (Gemini 2.5 Pro via OpenRouter, 34/34 periods, cassetted); ✗ bond.maximum v1 rent_threshold (span did not align) | re-record only if a text or the prompt changes |
| V6 cross-source | **✓ frequency v2, notice_period v2** (Justice Connect); ? bond v2 and lodgement v2; n/a historical | the 3 CAV snapshots (`rulegen snapshot` inside CAV's 03:00–08:45 UTC window) |
| V7 AustLII copy | inconclusive | hand-saved copies in `rulegen/sources/austlii/` (AustLII blocks bots) |
| V10 entailment | **runs from cassettes** (`rulegen/cassettes/nli/`, recorded in Colab 2026-10-05) | re-record only if a quote changes (`B-implementation/progress/phase-4-colab-nli.md`) |
| V15 differential oracle | stand-in skips (empty answer key) | route B's key → `independent_params.yaml` gains rules |

Independent of all of the above, every rule also has **`unexpected_candidates`**, which §4 says
blocks enabling. The parallel-regime regulations (rooming houses, caravan parks, site
agreements) used to leak in because the Regulations' DOCX files have no Part headings; since
2026-10-05 a Part-less regulation **inherits the Parts of the Act sections it cites "of the
Act"** (`discover._Parts`) and is excluded only when every one of them is in an excluded Part.
What is left are genuine neighbours in the Act (s 213A, s 409, s 428, the s 423 transfer
sections, the RTBA receipt regulations, the COVID rent-increase suspensions in the transitional
Part) and, for `notice_period`, keyword noise ("notice" + "rent" in "notice to vacate … rented
premises"). Each needs a reviewer to add it to `acknowledged:` in `targets.yaml` with a reason.

## Things that will bite you

1. **`LATCH_RULEGEN_SESSION_MODEL=claude-opus-5`** is needed to replay Phase 2's route A cassettes
   (`B-workaround/env.sh` sets it). Without it every cassette is "missing".
2. **Two passes.** V12 and V14 need a compiled pack but also decide status, so `compile_two_pass`
   compiles, verifies, recompiles with the feedback, and verifies again. `compile`, `verify`,
   `report` and `independent` all go through `Pipeline.from_cache`, so they produce the same pack
   as `all`.
3. **`inconclusive` never satisfies the gate.** `not_applicable` satisfies it only for V6
   (historical versions) and V9 (first versions) — `verify.SATISFIED_BY_NOT_APPLICABLE`.
4. **Route B must stay independent**: it never imports `extract_a`/`compile` (a test checks the
   imports), its prompt and descriptions are worded separately, and its few-shot examples are
   about a fictional Act with numbers that appear nowhere in the pack (also tested).
5. **`independent_params.yaml` never contains a route A value or boundary** — even its versions
   are merged on route B's own readings. Its header records the pack fingerprint so D's oracle
   can refuse a stale key (`integration/D/corpus/oracle_params.py`).
6. **Do not automate AustLII.** It serves a bot challenge; V7 works from hand-saved copies.
7. **A route B model failure is a `RouteBError`, not a crash.** `LangExtractClient` records why
   and stops calling for the rest of the run (a rejected key or exhausted quota does not heal
   mid-run); cassettes still replay and V5 says `inconclusive` for what is missing.

## Commands

    make rulegen              # all: discover, extract A+B, compile x2, verify, report
    make rulegen-verify       # CI-safe: V1, V8, V11, V12, V14 on the committed pack
    make rulegen-verify-full  # + V13; needs data/legal/raw (rulegen-acquire)
    make rulegen-snapshot     # route C snapshots (network, honours robots.txt Visit-time)
    make rulegen-extract-b    # route B (needs a Gemini or OpenAI key)
    make rulegen-report       # out/report.md + the rulegen block of docs/LEGAL_REVIEW.md

## 2026-10-08 — V10 reads the provision, bond rules signed off

- V10 now judges each claim against the quote's **provision** (its numbered subsection, or the
  whole short section with its heading), and for a regulation that fills in "section N(M) of the
  Act" the Act's subsection N(M) is put first (`entailment.premise`). "Penalty:" and "Note" lines
  are left out. The bare fragment ("the prescribed amount is $900.") could not support the claim,
  so `bond.maximum` failed V10 although the value was right.
- Current versions of `vic.bond.maximum` (v2) and `vic.bond.lodgement` (v5) are signed off in
  `rulegen/certifications.yaml` (D19) and enabled. Historical bond versions are still off on
  real failures (maximum v1 V5/V10, lodgement v2 V3/V10, lodgement v4 V2).

## 2026-10-17 — D21: legal resolutions, 13 of 15 versions enabled (AI analysis, no person)

Rebuilt offline from the committed cassettes:
`LATCH_RULEGEN_REPLAY_MODEL=gpt-5.5-2026-04-23 python -m rulegen all --mode session --route-b replay`
(exit 0; every pack-level check passed, V13 byte-identical, all V14 mutants killed).

| rule | versions now | enabled |
|---|---|---|
| bond.lodgement | v1 2011-01-01, v2 2011-09-01, v3 2012-01-01, v4 2019-04-03, v5 2021-03-29→ | all 5 |
| bond.maximum | v1 2011-01-01..2019-04-03, v2 2019-04-03..2021-03-29 (split), v3 2021-03-29→ | v3 only |
| rent_increase.frequency | v1 2011-01-01, v2 2019-06-19..**2020-03-29**, v3 **2021-03-28**..2021-03-29, v4 2021-03-29→ | all 4 |
| rent_increase.notice_period | v1 2011-01-01..**2020-03-29**, v2 **2021-03-28**..2025-11-25, v3 2025-11-25→ | all 3 |

The gap 2020-03-29 → 2021-03-28 in both rent-increase rules is the s 539 COVID-19 suspension
(displaced period). Version numbers moved: the old certified "notice v2 / frequency v3 / bond
v2" are now notice v3 / frequency v4 / bond v3. Their D19 sign-offs still apply (keyed by
effective_from and values).

What changed and why:
1. **V7**: independent raw-XML read of the authorised DOCX when no AustLII copy exists
   (`verify/text_copies.py`). It agrees with our parser on every quoted provision.
2. **Majority quote** (`extract_a.vote`): fixed lodgement 2011-09-01 (V3/V10) and 2019-04-03
   (V2), where sample 0 alone had quoted or labelled the wrong section.
3. **V10 premise** (`verify/entailment.py`): "(3) Subsection (1) does not apply …" now has s 31(1)
   in front of it; the 2011 $350 claim now passes.
4. **targets.yaml** resolutions with principle and reason for every structural quote,
   neighbouring provision, the COVID window (grounded in s 535 v092 and s 615 v096) and the
   2019-04-03 split. `resolved_by` states that it was AI analysis.

Still off: **bond.maximum v1 and v2** — V5 failed: route B abstained on `rent_threshold`. For
2011 its span did not align exactly; for 2019 it saw both $350 and $760 (reg 9). The route B
cassettes keep only the processed reading, not the raw spans, so this cannot be re-aligned
offline. See IMPLEMENTATION_PHASES.md P5.1.

Things that will bite you (new):
- `LATCH_RULEGEN_REPLAY_MODEL` is required to rebuild offline from the gpt-5.5 cassettes;
  without it the replay client looks for `claude-code-session:unknown` cassettes.
- A displaced period's start may be a non-commencement date only if a grounding passage prints
  it ("29 March 2020"). `grounding_problems` checks the passage is verbatim in the corpus.
- `split_at` must be the start of a discovery interval, or compile raises.
- `corpus/manifest.jsonl` was regenerated: its expected rule versions follow the new numbering,
  and syn-000049 (notice 2020-04-27) now expects `not_assessed` from both rent rules.
- Colab / open-model hooks: `LATCH_RULEGEN_ROUTE_A_BASE_URL/_MODEL/_API_KEY`,
  `LATCH_RULEGEN_ROUTE_B_BASE_URL/_API_KEY`; `company()` knows open-model vendors.
  Guide: `docs/notes/colab-model-server.md`.

## 2026-10-17 — P2: parameter-less rules and `vic.rent_increase.covid_suspension`

IMPLEMENTATION_PHASES P2.1 + P2.2. Rebuilt offline with the same command as D21
(`LATCH_RULEGEN_REPLAY_MODEL=gpt-5.5-2026-04-23 python -m rulegen all --mode session --route-b replay`,
exit 0, V13 byte-identical over 16 pack files and 5 golden files, every V14 mutant killed);
`python -m rulegen verify --pack-only` passes. **5 rules, 16 versions, 14 enabled** (the two
historical `bond.maximum` versions are still off on V5, P5.1).

**P2.1 — a rule with no values** (`targets.yaml` `params: {}`, `RuleTargetSpec.parameterless`):
- No route reads it: `Pipeline.extract`, `extract_b`, `read_secondary` and `record_session.record`
  skip it. `compile.no_reading` stands in for route A with an explicit "nothing to read"
  (`model: none:parameter-less`, no samples), so merge/render/evidence run unchanged.
- Value checks are written as `not_applicable` (`compile.run_rule_checks`: V2-V7, V9, V10) and
  the gate is `CheckSet.rule_verified` / `rule_blocking` over the interval-wide results, with
  `SATISFIED_BY_NOT_APPLICABLE_WITHOUT_VALUES`. What it must still pass: **V8, V12, V14** (plus
  V1/V11/V13 for the pack). Pass 1 therefore leaves it off ("rule: V12:not run, V14:not run")
  and pass 2 enables it, exactly like a valued rule. The citation status is `rule_status`.
- Evidence gains `parameterless: true` and `rule_status` only for such a rule, and
  `resolutions.in_force` only when set, so every other evidence file kept its bytes.
- `independent_params.yaml` lists it by dates alone (no route contributes anything).

**`in_force` window** (`resolutions.InForce`, `compile.apply_in_force`): the only period a rule's
own provision operates. The timeline is clipped to it and the first version starts on its first
day even when the provision's text only appears later (s 535 backdates Part 16 to 29 March 2020;
it was inserted in v092, 2020-04-25). Bounds are grounded like a displaced period's
(`Resolutions.windows` feeds `grounding_problems`, `grounded_dates`, `known_dates` and the
pack-only verify). V8 now passes a version that starts on a stated date with no boundary
(`dates._boundary_check`); any other boundary-less start is still `inconclusive`.

**P2.2 — `vic.rent_increase.covid_suspension` v1**, 2020-03-29 → 2021-03-28, anchor
`notice_date`, no inputs, `breach_when: "True"`, citation RTA s 539, `machine_verified`, enabled.
Decision on the input: none. s 539(2) prohibits *giving* the notice, so the increase's date and
amount do not matter; s 542 (no breach for a COVID-19 reason) covers lease terms and ss 89 /
Part 2 Div 5 only, not s 539 (read from v092). Limit, stated in `compute_note`: s 539(1) (the
increase itself) is not tested separately, so a notice dated before the window for an increase
inside it is not caught. Discovery: one interval [2020-04-25, 2021-03-28) (s 539 + s 44 by
reference); neighbours s 34A and the four parallel freezes (552/562/572/585) acknowledged.
Golden cases: the date probes plus "notice on the first/last day breaches".

Things that will bite you (new):
- `act_version` is 90 (the Act in force on 2020-03-29), and **s 539 is not in v090's text**: the
  report's citation lookup will say "Section text is unavailable" for this rule until P7.1 lets
  a citation resolve to the version the section first appears in (v092) or to the version in
  force on the anchor date.
- `corpus/oracle.py` `RULES` does not list the new rule, so the evaluation's expected results
  ignore it (request: `docs/requests/2026-10-17-rulegen-to-corpus-covid-suspension-oracle.md`).
- `generated_by` carries the repo HEAD (`_git_sha`), so every pack file changes when HEAD moves
  even if nothing else did: this rebuild moved it from `0e0483baabc6` to `3f897e66f623`.

## 2026-10-19 — D27: `vic.bond.maximum` v2 enabled, 16 of 16 versions

Route B for the two 2019 intervals was re-read live with `gemma3:12b` on Colab through the
Cloudflare tunnel (`docs/notes/colab-model-server.md` §5; the model was pulled through the
tunnel's `/api/pull`):

    LATCH_RULEGEN_ROUTE_B_BASE_URL=https://<tunnel>/v1 LATCH_RULEGEN_ROUTE_B_API_KEY=<token> \
    LATCH_RULEGEN_ROUTE_B_MODEL=google/gemma3-12b-latch \
    python -m rulegen extract-b --mode live --rule vic.bond.maximum \
      --interval vic.bond.maximum@2019-04-03 --interval vic.bond.maximum@2019-07-01

Then rebuilt offline (exit 0, V13 byte-identical, every V14 mutant killed, `verify --pack-only`
passes):

    LATCH_RULEGEN_REPLAY_MODEL=gpt-5.5-2026-04-23,claude-cli:claude-opus-5-5 \
    LATCH_RULEGEN_ROUTE_B_MODEL=google/gemma3-12b-latch,google/gemini-2.5-pro \
    python -m rulegen all --mode session --route-b replay

Only `vic.bond.maximum.v2.yaml` and its evidence changed. What it took:
- **Route B param notes** (`extract_b.PARAM_NOTES_B`): earlier gemma3/phi4/qwen2.5 readings had
  only the name `long_lease_threshold` and read reg 9's $760 as `rent_threshold`, s 34's "5
  years" as the limit, or nothing. The note is appended to the prompt and added to the cassette
  key only in a request that asks for that param, so every other key is unchanged. The four
  older 2019 cassettes (gemma 17 Oct, phi4, qwen) are no longer served; kept as a record.
- **V10**: a claim for `long_lease_threshold`; `_ACT_SUBSECTION_REF` now also matches "section
  31(3)(b) of the Act", so reg 9's premise starts with s 31(3). No recorded premise changed.
- **V5** compares as decimals; route B writes one spelling per unit (`_canonical`: "1.00"
  months → "1", "350" AUD → "350.00"), so the independent key did not split at 2019-07-01.
- **targets.yaml**: the conflict policy (D27) in the principles block, cited by the reg 9
  resolution; s 31(2)(c) quoted on its own resolved as `exception_outside_lease`.
- `independent_params.yaml` gains `long_lease_threshold: 760.00` for 2019-04-03..2021-03-29 and
  `corpus/manifest.jsonl` was regenerated (`python -m corpus.generate`): 2019-2021 bond cases now
  carry expectations, and the committed file also picks up the `covid_suspension` and
  bond.maximum v1 expectations it had missed (it predated both).
- **Corpus** (`corpus/inject.py`): a lease that already breaches exactly one rule as drawn is left
  as it is and recorded in `injected` with `how: as_drawn`. syn-000049 (notice 2020-04-27, inside
  the s 539 window) breaches covid_suspension whatever else is done, so every injected breach was
  rejected and the last attempt moved its notice out of the window, losing the corpus's only
  s 539 case. It now expects `breach` from covid_suspension (the 2026-10-17 request) and no
  longer carries an injected bond.lodgement breach; its PDF changed, so its three clean-tier VLM
  cassettes were re-recorded (`latch.evaluation.record`, claude-cli:claude-opus-5-5).
  `test_every_rule_has_breach_and_compliant_cases` no longer asks covid_suspension for a
  `compliant` case: s 539 has none.

Things that will bite you (new):
- Route B's prompt is no longer fully described by `prompt_sha`: a `PARAM_NOTES_B` text is part
  of the key through `param_notes`. Changing a note re-keys only the requests that carry it.
- The tunnel URL changes every time the Colab cell restarts; nothing in the repo stores it.

## 2026-10-21 — D32 lease facts (synthetic-lease evaluation step 3)
- Four new rules (targets.yaml, templates): `vic.bond.not_lodged` (parameter-less, `stated: [bond_lodgement]`),
  `vic.rent.advance` (s 40/41; params advance_months, weekly_advance_weeks (new unit "weeks"),
  rent_threshold, long_lease_threshold only_with reg 9), `vic.rent_increase.term_frequency` and
  `.term_notice` (s 44, anchored on assessment_date). `vic.bond.maximum` tests `total_security`
  (bond + other deposits, s 3). New guidance source `cav_paying_rent` (snapshot 2026-10-21).
- Paid runs (2026-10-21), new rules only: route A via `claude-cli:claude-opus-5-5`, 72 calls,
  ~74k output tokens; route B `gpt-5` (OpenAI) 24 intervals; route C `gpt-5` on 5 guidance readings.
  All route A values correct and unanimous (1 month / 2 weeks / $350 -> $900, $760 reg 9;
  6 -> 12 months; 60 -> 90 days).
- Result: 22 of 31 pack files enabled. Enabled new: bond.not_lodged v1, rent.advance v3
  (2021-03-29..2025-11-25), term_frequency v1, v2, v4, term_notice v5 (current law).
  Disabled: rent.advance v4 (current) and term_frequency v5 (current) on V6 inconclusive
  (gpt-5 + LangExtract read nothing from the CAV pages); rent.advance v1-v2, term_frequency v3,
  term_notice v1-v4 on V5 (gpt-5 returned no grounded span). A Gemini/OpenRouter route B and
  route C read (as the older rules used) would likely clear these; not done (no key).
- Fixes: `ClaudeCliClient` passes the system prompt as a file (Windows `claude.cmd` cut the argv at
  the first newline and dropped `--json-schema`; same bug as extraction, 99ea70f) + test.
  `run_all`'s same-company guard is now per interval (replay lists several models per route).
  V10: `entailment.SECTION_CLAIMS` picks the claim by the provision a value is quoted from
  (rent_threshold quoted from s 40(2) is about rent in advance, not the bond).
- Full rebuild: `LATCH_RULEGEN_REPLAY_MODEL=gpt-5.5-2026-04-23,claude-cli:claude-opus-5-5
  LATCH_RULEGEN_ROUTE_B_MODEL=google/gemma3-12b-latch,google/gemini-2.5-pro,gpt-5
  python -m rulegen all --mode session --route-b replay` (offline, V13 identical).
