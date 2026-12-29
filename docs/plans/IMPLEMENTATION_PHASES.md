# IMPLEMENTATION_PHASES.md — everything still to build, in Claude Code-sized phases

Written 2026-10-17, after the rule-resolution work (D21) and the Colab model channel
(`docs/notes/colab-model-server.md`). This plan covers every item in the "disabled / not built /
needs a person" inventory that is **not** done yet. It is a plan only: nothing below has been
implemented.

## How to use this file

- One **task** (`P3.2`, …) = one Claude Code session (Opus 5.5). Each one is sized to finish,
  with tests, inside a single session. Larger tasks are already split.
- Start a session with:

  > Read CLAUDE.md, docs/plans/IMPLEMENTATION_PHASES.md and the plan file(s) named in task Pn.m.
  > Do task Pn.m only. Run the "Done when" checks before you stop, and write your handover in
  > docs/phase-notes/<folder>.md.

- **No git commands are assumed in any task.** The person running the session commits.
- Ownership rules (`CLAUDE.md`) still apply. Tasks that cross a folder say so; for a team
  project, open the request file first or get the second approval the shared surface needs.
- 🧑 marks work that needs a **person** (a decision, a signature, a real phone, labelling).
  Claude can prepare everything around it but must not pretend to do it.

## Dependency overview

```
P0 quick fixes ──┬─> P1 CI ───────────────┐
                 ├─> P2 COVID-suspension rule
                 ├─> P3 evaluation harness ──> P4 corpus tiers ──> P3.5 eval gate in CI
                 ├─> P5 Colab re-reads (bond.maximum 2011-19, cassettes)
                 ├─> P6 classifier ONNX + prod mode
                 ├─> P7 report disclosures + citation fix
                 ├─> P8 privacy (NER, addresses, APP 8)
                 ├─> P9 legal corpus gaps (PDF fallback, IOLA 38I, rttr2021)
                 ├─> P10 retrieval (Part column, RT5 verify, wiring)
                 ├─> P11 web hardening
                 └─> P12 missing architecture / integration tests
P1 + P3 + P11 ──> P13 deploy (Fly.io + S3 + Vercel)
```

---

## P0 — Quick fixes and stale docs (1–2 sessions)

| Task | What | Files (owner) | Done when |
|---|---|---|---|
| ~~P0.1~~ | **Done 2026-10-17** (`docs/phase-notes/web.md`). Regenerate the web API types so the RTBA receipt date is accepted (`supportsBondLodgedDate` becomes true). Run `pnpm gen:api`, then fix any type errors; update `web/README.md` "Live integration". | `web/src/lib/api/*` (C) | `pnpm typecheck && pnpm lint && pnpm test && pnpm build` pass; the receipt-date field is enabled in a live build |
| ~~P0.2~~ | **Done 2026-10-17** (`docs/phase-notes/web.md`). Map the API error codes the web gets wrong: `rate_limited` (the web expects `rate_limit`), `over_budget`, `no_case`, `unknown_field`, `invalid_request`, `not_ready`. Add a Node test that every `code` in `latch/api/openapi.json` responses has a message. | `web/src/lib/flow-messages.ts`, `web/tests/` (C) | new test passes; no error code falls through to "Something went wrong" |
| ~~P0.3~~ | **Done 2026-10-17**; 🧑 the `CLAUDE.md` edit still needs its two approvals. Docs: `docs/INTERFACES.md` row for contract **1.1.0**; close the resolved request files (add a "Resolved" footer, don't delete); update `docs/phase-notes/rulegen.md` and `docs/phase-notes/rules.md` to the 12+ version pack; note in `CLAUDE.md` that the default branch is `master` (🧑 two approvals). | docs (shared) | the stale "4 rules, 2 versions each" summary is gone from the phase notes |
| ~~P0.4~~ | **Done 2026-10-17**; 🧑 contract-fixture change, two approvals (`docs/phase-notes/extraction.md`). Fix the `clauses.json` fixture: add the item 7 clause (`docs/requests/2026-10-05-extraction-to-contracts-…`). Contract-fixture change (🧑 two approvals). Then drop the overlap workaround in `test_segment.py`. | `latch/contracts/fixtures/` (shared), `latch/extraction/tests` (A) | contracts and extraction tests pass |
| ~~P0.5~~ | **Done 2026-10-17**: `rulegen/out/{sections,targets,extract}/` and `rulegen/out/report.md` are gitignored. | `.gitignore` | — |
| ~~P0.6~~ | **Done 2026-10-17**: nothing outside rulegen pins a version; the `@1` ids in contract fixtures and rules tests are self-contained examples, so no fixture changed. The 2026-10-17 rebuild (D21) renumbered rule versions. Check nothing outside rulegen pins a version number: `grep -rn "notice_period@2\|frequency@3\|maximum@2" latch web docs`, and update `latch/contracts/fixtures/determination_*.json` only if a contract test needs it (🧑 two approvals). | fixtures (shared) | `make check` passes |

## P1 — Make CI enforce what it claims (1–2 sessions + 🧑)

| Task | What | Done when |
|---|---|---|
| **P1.1** 🧑 | Ask Monash IT for a GitLab runner with the **Docker executor** (or register one on a team machine). Without it, `db`, `migrations`, `integration`, `web` stay manual. | a runner tagged `docker` exists |
| **P1.2** | **Prepared 2026-10-17, switched off (D22)**: the jobs turn automatic when the project variable `LATCH_DOCKER_RUNNER=1` is set after P1.1 (`docs/phase-notes/tests.md`). Once P1.1 exists: make `db`, `migrations`, `integration`, `web` automatic (remove `when: manual` / `allow_failure`), add `tags: [docker]`; put the `types` (mypy) job back, with `--cache-dir` on the runner and a `timeout`; add `pnpm test` and Playwright (`pnpm e2e` against the mock build) to `web`. Record as D22. | an MR pipeline runs all jobs green |
| ~~P1.3~~ | **Done 2026-10-17** (`scripts/git-hooks/pre-push`; also fixed `alembic.ini` for checkouts whose path has a space). Until P1.1: add `make ci-local` (`mk/tests.mk`) that runs every manual job against `make dev-up`, plus a pre-push hook script under `scripts/` (opt-in) that runs `make check e2e-stub`. | `make ci-local` passes locally |

## P2 — The COVID-19 rent-freeze rule (2–3 sessions)

D21 cut 2020-03-29 → 2021-03-28 out of both rent-increase rules (they answer `not_assessed`
there). This phase adds the rule that actually applies in that window.

| Task | What | Files |
|---|---|---|
| **P2.1** | Teach rulegen a **parameter-less rule**: a `targets.yaml` entry with `params: {}` needs no model reading. `extract_a`/`extract_b` skip it, `compile` builds versions straight from discovery intervals, V2–V5/V10 are `not_applicable`, and V1/V8/V11/V12/V14 still run. Add `SATISFIED_BY_NOT_APPLICABLE` handling for value checks on a rule with no values. Tests. | `rulegen/*` (B) |
| **P2.2** | New rule `vic.rent_increase.covid_suspension`: seed `rta1997vic/539`, anchor `notice_date`, required input `increase_effective_date` (or none — decide from s 539(2): giving the notice was itself prohibited), `breach_when: "True"` within its single version, effective 2020-03-29 → 2021-03-28 (grounded dates, D21), template `templates/vic.rent_increase.covid_suspension.yaml.j2`, citation s 539. Generate, verify, golden cases. | `rulegen/targets.yaml`, `rulegen/templates/` (B) |
| **P2.3** | Report copy: `rule.vic.rent_increase.covid_suspension.*` keys in `latch/report/locales/en.yaml` (all five outcomes plus `scope`); the rules test that checks required message keys must pass. | `latch/report/locales/en.yaml` (C) |

Done when: `python -m rulegen all --mode session --route-b replay` exits 0; a notice dated
2020-06-01 gives `breach` from the new rule and `not_assessed` from the other two; all rule,
report and architecture tests pass.

**Done 2026-10-17 (D23)**: P2.1-P2.3 as above; handover in `docs/phase-notes/rulegen.md`,
`report.md` and `tests.md`. Follow-ups: the corpus oracle (request
`2026-10-17-rulegen-to-corpus-covid-suspension-oracle`) and the s 539 citation text (P7.1).

## P3 — The evaluation harness and eval gate (4–5 sessions)

Spec: `docs/plans/evaluation.md`. Currently only a skeleton exists.

| Task | What |
|---|---|
| **P3.1** | `latch/evaluation/runner.py`: `run_case(case, components, settings) -> CaseResult`, the same ports in the same order as `jobs.pipeline`, with no DB, using `latch.jobs.logic` for the gate and timeline. Evaluation mode. Unit tests with stub components and the committed `corpus/manifest.jsonl`. |
| **P3.2** | `metrics.py` (field accuracy per tier, gate precision/recall, rule outcome accuracy vs `expected_rules`, classifier metrics via `latch.classifier.metrics`, Wilson CIs) + `report.py` (markdown + JSON). |
| **P3.3** | `harness.py` + `python -m latch.evaluation` + `make eval` (replay mode: `LATCH_EXTRACTION__MODE=replay`). Cassettes for the clean tier are recorded on Colab (P5.2); until they exist, `make eval` runs with the stub extractor and says so in its report. |
| **P3.4** | `gate.py` + `thresholds.yaml` + `baseline.json` (a safety policy: 🧑 two approvals on thresholds) + the test that the gate catches a deliberately broken rule (`tests/test_gate_catches_broken_rule.py`). |
| **P3.5** | CI job `eval-gate` (after P1.1) running `make eval` and failing on a regression; also a test that `independent_params.yaml` matches the pack fingerprint. |

Done when: `make eval` prints a report over 120 cases offline; a mutated rule fails the gate.

## P4 — Corpus scan and photo tiers (2–3 sessions)

Spec: `docs/plans/corpus.md` K1/K5/K6. Clean tier only today.

| Task | What |
|---|---|
| **P4.1** | `corpus/degrade.py`: scan tier (rasterise the clean PDF at 150–200 dpi, rotation ±1.5°, noise, JPEG artefacts, as an image-only PDF) and photo tier (perspective warp, uneven lighting, crop) with OpenCV, all seeded and deterministic. Manifest `tier` values; `field_boxes` transformed with the same homography. |
| **P4.2** | Regenerate the manifest (keep seed 7 for the clean tier), update privacy's recall test to report per tier, and update the corpus tests. Check the real `TextLayer` reads the scan tier (OCR) and record recall numbers in `docs/phase-notes/corpus.md`. |
| **P4.3** (optional) | docxtpl templates of the real prescribed forms + LibreOffice rendering in `Dockerfile.corpus` (🧑 confirm the forms' licence). |

## P5 — Model re-reads on Colab (🧑 runs Colab; 1–2 sessions to prepare and absorb)

Uses `docs/notes/colab-model-server.md`. A person has to run the notebook (Google account, GPU).

| Task | What |
|---|---|
| **P5.1** | **Unlock `vic.bond.maximum` v1 (2011-01-01 → 2019-04-03) and v2 (2019-04-03 → 2021-03-29)** — the only two versions still off after D21, both on V5 (route B abstained on `rent_threshold`). **v1**: route B's span "did not align exactly". The cassettes keep only the processed reading, so the fix needs a live re-read: change `extract_b.reading_from_spans` to also accept a span whose text equals the quote after `latch.legal.normalise` (still exact, just normalised), record the raw spans in the cassette from now on, and re-read route B on Colab. **v2**: route B saw both $350 and $760 — correctly, because reg 9 prescribes $760 for 5-year-plus standard-form leases. The right fix is to model it: add a `long_lease_threshold` param (template `vic.bond.maximum.yaml.j2`), a derived fact `fixed_term_over_5_years` from `start_date`/`end_date` in `latch/rules/derive.py` (bundle A; a periodic lease → false), `rent_threshold` chosen by that fact in the expression, then route A + B readings for the new value on Colab. Re-reading route B for every interval changes V5's comparison everywhere: review the enabled set afterwards. |
| **P5.2** | Record extraction cassettes for the corpus clean tier with `qwen2.5vl-7b-latch` (mode A, `LATCH_EXTRACTION__MODE=record`) via a new script `latch/evaluation/record.py` (part of P3). Commit `latch/evaluation/fixtures/vlm/`. |
| **P5.3** | Re-score the LLM classifier with an open model (`LATCH_CLASSIFIER__LLM_MODEL=qwen2.5-7b-latch`) on the public test half; add a row to `docs/phase-notes/classifier-results.md`. |

## P6 — Classifier to production (2–3 sessions + 🧑 labels)

| Task | What |
|---|---|
| **P6.1** 🧑 | People check the 70 AI-labelled test clauses (`data/public/FILLING.md`) and set `human_verified: true`; write and double-annotate the 280 annotation slots (`ANNOTATION.md`). Claude can build a small labelling helper (a CLI that walks the file and records answers) but must not fill in labels. |
| **P6.2** | `onnx` mode: export the `embed` (or `finetune`) model to ONNX (`optimum`), `OnnxClassifier` with sha-pinned artefact and `tokenizers` + `onnxruntime` only (no torch in prod); tests with a tiny exported model. Removes the `NotImplementedError` in `build_classifier`. |
| **P6.3** | Pick the production mode (🧑 decision; notes recommend `llm` with `keywords` fallback) and the embed review threshold on human-checked labels before scoring the test half again. |

## P7 — Report correctness and disclosures (1–2 sessions)

| Task | What |
|---|---|
| **P7.1** | **Citation version bug**: `Composer._citation` rejects a resolved section unless `section.version_no == citation.act_version`, so `vic.rent_increase.frequency` (s 44 changed at v101/v111) and `vic.bond.lodgement` (s 406 changed at v114) show "Section text is unavailable" for most current dates. Compare on what matters — act, section, and that the interval covers the anchor date — and show the section as in force on that date. Tests with the snapshot resolver. |
| **P7.2** | Disclosures from D21: when a rule's evidence lists `exception_outside_lease` / `narrower_case_conservative` resolutions, add a short line to the item or to `not_checked` (e.g. "A higher bond is allowed if VCAT has made an order under s 33"). Needs the treatment passed to the report: either a new field on `RuleResult` (contract change 1.2.0, 🧑 two approvals) or locale text per rule version keyed by message key. Prefer the locale route. |
| **P7.3** | `Locale` still allows `zh-Hans` but only English exists: either remove `zh-Hans` (contract change) or stop caching an English report under the `zh-Hans` key (`jobs/stages.report`, `api/routes/reports`). |
| **P7.4** | 🧑 Review the English report copy and set `_meta.review_status` in `en.yaml`. |

**Done 2026-10-18** (`docs/plans/phase-7-plan.md`; handover in `docs/phase-notes/report.md`
and `legal.md`): citations resolve by act/section/date (and s 539's retrospective window), the
snapshot holds every cited section (built offline), disclosures by locale key
`rule.<id>.v<n>.disclosure`, reports cached under `served_locale` (no `zh-Hans` rows), copy
AI-reviewed (`review_status: ai_reviewed`, 🧑 `human_review: pending`).

## P8 — Privacy decisions and NER (1–2 sessions + 🧑)

| Task | What |
|---|---|
| **P8.1** 🧑 | Decide APP 8 (overseas model processing): an in-region endpoint, or qualify the privacy claim. Record as a D-entry; update `docs/PRIVACY.md` §6 and the web privacy text. |
| **P8.2** 🧑 | Decide `redact_addresses`. If yes, flip the default and extend the recall test to addresses. |
| **P8.3** | Free-text name detection behind `ner_enabled`: add `presidio-analyzer` + `spacy` (`en_core_web_sm`) to the `privacy` group (🧑 `pyproject.toml` approval), a `PresidioPersonDetector` feeding `detect()` with the same money/date guard, recall/precision tests on the corpus (names in additional terms, e.g. "Alex may keep a cat"). |

**Done 2026-10-18 (D26)** (`docs/plans/phase-8-plan.md`; handover in `docs/phase-notes/privacy.md`):
overseas processing disclosed (PRIVACY.md §6, web copy) with a prod residency guard for a
`forbidden` policy; `redact_addresses` on (address recall clean/scan 100 %); Presidio NER behind
`ner_enabled` (free-text recall 92.6 %, precision 98.4 %). 🧑 still open: an in-region provider
agreement if the team wants to drop the qualification; `pyproject.toml` two approvals.

## P9 — Legal corpus gaps (2–3 sessions + 🧑)

| Task | What |
|---|---|
| **P9.1** | PDF fallback for the 32 PDF-only Act versions (v010–v054) and `rtr1998vic`: `extract_sections_pdf` with pdfplumber, keyed on section-heading patterns, writing the same `SectionRecord`s; a cross-check against the first DOCX version (v055) for unchanged sections. Then rulegen discovery reaches back to 1998 (new intervals, so new route A/B readings → P5). |
| **P9.2** | IOLA duplicate `38I`: disambiguate by inserting Act (from the side note) into a section id suffix, or store both under `38I`/`38I-2`, with a test. Needed before IOLA is used for time computation. |
| **P9.3** 🧑 | Supply `rttr2021vic`'s commencement date (as-made instrument) in `sources.csv`; replace the 25 wrong IOLA "Information Notice" files; confirm the legislation licence in writing. |

**Done 2026-10-18** (`docs/plans/phase-9-plan.md`; handover in `docs/phase-notes/legal.md`):
PDF fallback with bridging (v054↔v055: 98.9 % of sections bridged, the rest real amendments),
wired into ingest, the offline snapshot and (opt-in) rulegen; python-docx smart-tag word loss
fixed (`PARSER_VERSION` 2); IOLA `38I`/`38I-2`; `rttr2021vic` dated 2021-03-29; Information
Notice files quarantined with a verify guard. 🧑 still open: the licence in writing, and
fetching the IOLA pre-2011 PDFs / a complete v010 from the robots-disallowed file host.
Rulegen reaching back to 1998 (`LATCH_RULEGEN_PDF_FALLBACK=1`) needs new readings (P5).

## P10 — Retrieval to "usable" (2–3 sessions) — optional for the MVP

| Task | What |
|---|---|
| **P10.1** | Store each section's Part (`act_sections.part`, `legal_chunks.part`; a `legal` migration via `make migration SCOPE=legal`) and exclude the `parallel_regimes` Parts in search; re-run `make retrieval-eval` (expected gain: recall@8 0.77 → ~0.85). |
| **P10.2** | RT5 `latch/retrieval/verify.py`: an NLI check that a retrieved passage supports a claim before any report uses it. |
| **P10.3** | Decide whether retrieval appears in the report at all; if so, wire `Deps.retriever` and a report section, behind `retrieval.enabled`. |

## P11 — Web hardening (2 sessions + 🧑 devices)

| Task | What |
|---|---|
| **P11.1** | Live-build Playwright test against the real API (docker compose + uvicorn + worker in stub mode) covering upload → review → report → delete. |
| **P11.2** | Show the rate-limit `Retry-After` and a friendly 503 over-budget message; disable "Check my lease" during a 429 back-off. |
| **P11.3** 🧑 | Test on real phones (iOS Safari, Android Chrome): camera capture, HEIC, PWA install. Claude prepares a checklist page; a person runs it. |

**2026-10-18**: the full stack runs locally for real (README "Run the whole app locally"):
live extraction and the llm classifier through the Claude CLI, the legal corpus ingested, and
`make web-live-smoke` driving a browser through upload → review → report → delete with no
mocks (P11.1's manual half; `docs/phase-notes/web.md`). The CI version still needs P1.1.

## P12 — Missing architecture and integration tests (2 sessions)

From `docs/plans/tests.md`, not yet present: `test_no_network_in_engine.py`,
`test_determinism.py`, `test_effective_dating.py`, `test_engine_output_is_language_free.py`,
`test_gate_threshold.py` (architecture); `test_e2e_gate.py`, `test_e2e_purge.py`,
`test_e2e_idor.py`, `test_migrations.py`, and `test_e2e_replay.py` after P3/P5 (integration).
Each must be seen to fail once (break the thing on a scratch copy, watch it go red).

## P13 — Deploy (2–3 sessions + 🧑 accounts)

Spec: `docs/plans/github.md` "Deploy". Needs P1, and P8.1 decided.

| Task | What |
|---|---|
| **P13.1** | `deploy/Dockerfile` (python:3.12-slim, tesseract + poppler, `uv sync --frozen --no-dev --group extraction --group classifier --group privacy`, no torch), `fly.toml` (api + worker process groups, `syd`, `release_command = "alembic upgrade heads"`, `/healthz` check). Build locally. |
| **P13.2** | `deploy/scripts/bucket-setup.sh`: S3 bucket in ap-southeast-2, `raw/` 1-day lifecycle, CORS for the web origin's presigned PUT; managed Postgres with `vector` + `btree_gist`. |
| **P13.3** 🧑 | Create the Fly, AWS and Vercel accounts and secrets; set `LATCH_API__CLIENT_IP_HEADER` to the proxy's overwritten header; Sentry DSN; first deploy (it must refuse to start with stubs — that proves the wiring guard). |

---

## Items that stay with people (🧑) — summary

Legal sign-off by a lawyer (`require_certified`); APP 8 and address-redaction decisions; the
legislation licence; human labels for the classifier; the report copy review; real-phone
testing; CI runner, cloud accounts and secrets; ratifying D1–D21; any two-approval change to
the shared surface. Claude Code can prepare, check and document all of these, but a person has
to make them.
