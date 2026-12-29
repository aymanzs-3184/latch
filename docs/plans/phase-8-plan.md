# Phase 8 plan — privacy decisions and NER (IMPLEMENTATION_PHASES P8.1–P8.3)

Written 2026-10-18. Plan → implement → verify, one task at a time; the workboard is updated as
each step lands. Workboard rule as in `phase-5-plan.md`: decisions marked 🧑 are taken here by AI
analysis, recorded as a D-entry with the reasoning, and left open for a person to overturn.

## Workboard

| Task | Status | Notes |
|---|---|---|
| P8.1a decision D26 (APP 8): qualify the claim + residency guard | **done** | D26 appended |
| P8.1b `latch/privacy/residency.py`, prod wiring check, PRIVACY.md §6, web text | **done** | `test_residency.py`, wiring test, `web/tests/privacy-copy.test.mjs` |
| P8.2a decision: `redact_addresses = true`; premises labels; propagation | **done** | label never spans a line (bug found on the scan tier) |
| P8.2b manifest `addresses` (premises) + recall test per tier for addresses | **done** | clean 120/120, scan 114/114, photo 100/108 |
| P8.3a `presidio-analyzer` + `spacy` + `en_core_web_sm` in the `privacy` group | **done** | `uv lock`; model wheel pinned by URL |
| P8.3b `PresidioPersonDetector` feeding `detect()`; `ner_enabled` builds it | **done** | + first names of labelled people when NER is on |
| P8.3c recall/precision on the corpus with free-text names in additional terms | **done** | recall 92.6 % (889/960), precision 98.4 % (427/434) |

Deviations from the plan, found while measuring:
- Annotating `addresses` by re-drawing parties was wrong for 17 cases: the injection generator's
  sequence depends on the oracle, which changed after the manifest was written. The premises is
  read from each case's clean text layer instead (`annotate_addresses(manifest, out_dir)`).
- Analysing each line separately as well as the page gained 1 point of NER recall at 3× the
  cost; dropped. Propagating labelled people's first names (with NER on) gained 13 points.
- spaCy joins an unpunctuated line to the next ("Kai Rossi" + newline + "Dev"); spans are split at line
  breaks. Email addresses no longer count as lower-case uses of a word ("dev.dang@…").

Verified 2026-10-18: `pytest latch/privacy latch/jobs -m "slow or not slow"` 207 passed (DB up);
ruff, mypy, lint-imports clean. Pre-existing and out of scope: 8 corpus regenerate tests fail
because the committed manifest's `expected_rules` predate the oracle's `covid_suspension` and
the P5 `independent_params.yaml` (P5.1e still todo); `addresses` itself regenerates identically.

## P8.1 — APP 8 (overseas model processing)

Facts: the extractor's default endpoint is `https://api.openai.com/v1` (processes in the US); the
`claude-cli` provider sends to Anthropic (US); the classifier's `llm` mode defaults to the same
OpenAI URL. The data sent is *redacted* text and *painted* images, but a lease page is still about
an identifiable tenancy. No Australian-region endpoint is configured or contracted today.

**Decision (D26): qualify the claim, and make the qualification enforceable.**
- Latch does not claim that data stays in Australia. PRIVACY.md §6 and the web privacy line say
  that redacted page images and text are sent to the model provider, which may process them
  outside Australia, and name the provider/country for the default configuration.
- `PrivacySettings.overseas_model_processing: Literal["disclosed", "forbidden"] = "disclosed"` and
  `in_region_model_hosts: tuple[str, ...] = ()`. `latch/privacy/residency.py` lists every model
  endpoint the configuration will send document-derived data to (extraction in live/record mode,
  classifier in `llm`/`hybrid-llm` modes) and `residency_problems(settings)` returns those whose
  host is not in `in_region_model_hosts` when the policy is `forbidden`.
- `jobs/wiring.build_deps` refuses to start in prod when there are residency problems — so a team
  that switches the copy to "stays in Australia" (`forbidden`) cannot run with an overseas
  endpoint by accident. Moving in-region later is configuration only (e.g. an AWS Bedrock or Azure
  OpenAI endpoint in an Australian region added to `in_region_model_hosts`).
- Rationale: "qualify" is true today with no new contract or account; "in-region" needs a
  provider agreement a person must sign (🧑, left open in D26).

Tests: residency unit tests (default disclosed → no problems; forbidden + api.openai.com →
problem; forbidden + listed host → none; stub/replay modes send nothing); wiring refuses prod.

## P8.2 — `redact_addresses`

**Decision: yes, default `true`.** The premises address is not one of the six fields, no rule
reads it, and it is the most identifying string left on a redacted page — and that page goes to an
overseas processor (P8.1). The guard keeps money and dates, so no lease field can be lost.
- `ADDRESS_LABEL_RE` gains the premises labels: "Address of (the) (rented) premises", "Premises
  address", "Rented premises:", and a bare "Address:" label (colon or OCR ";" required, like role
  labels). A label ending its line takes the next line when that line looks like an address
  (has a number and a capitalised word, or a state/postcode).
- Propagation: an address a label found anywhere is redacted wherever else it appears (as names).
- `corpus/schema.py` gains `addresses: list[str] = []`; the generator fills it with the premises;
  the committed manifest is annotated in place by re-drawing each case's parties with the same
  seeded generator (`python -m corpus.generate --annotate-addresses`) — no document bytes change.
- `test_recall.py` tallies addresses separately per tier and gates them like PII when
  `redact_addresses` is on.

## P8.3 — free-text names (NER)

- `privacy` group: `presidio-analyzer`, `spacy`, and `en_core_web_sm` (URL wheel, pinned 3.8.0).
  `uv lock`; the Deploy image already installs `--group privacy`.
- `latch/privacy/ner.py`: `PersonDetector` protocol (`find(text) -> list[(start, end)]`) and
  `PresidioPersonDetector` (Presidio `AnalyzerEngine` over spaCy `en_core_web_sm`, entity
  `PERSON`, score ≥ 0.6). Lazy-loaded once per process. Spans are trimmed and filtered: every token
  must pass `is_name_token`, none may be a party/role word, legal-instrument word, month, or
  stop-word; a span the lexicon already finds is left to it.
- `detect(..., person_detector=None)` adds its hits as `PERSON`; the money/date guard applies
  automatically (it runs on all hits). `RuleBasedRedactor(person_detector=...)`;
  `build_redactor` builds Presidio when `ner_enabled` (and fails with a clear message if the
  model is missing, instead of today's unconditional failure).
- Corpus test (slow): for every clean/scan case, append additional terms that name the renter in
  prose ("<First> may keep a cat", "<First Last> will pay the water bill", "Keys are with
  <First>"), redact, and report free-text-name recall and NER precision (share of NER-only spans
  that cover injected names). Gate: recall reported; precision ≥ 0.9; no lease field lost;
  existing recall gates still pass. Unit tests use a fake detector, so the default test run needs
  no model.

`ner_enabled` stays **false by default** until the measured numbers are reviewed; the decision
is recorded with the numbers.

## Done when

Privacy, jobs (wiring), corpus tests and the slow recall tests pass; ruff/mypy/lint-imports
clean; D26 appended; `docs/PRIVACY.md` and `docs/phase-notes/privacy.md` updated.
