# Evaluation handover

## 2026-10-17 — P3.1 single-case runner

Implemented on `evaluation/p3-harness`, based on master `920515e`.
P3.1 code and its unit tests are in place. This is not the complete P3 harness,
and the full-project acceptance checks are not all green locally (see below).

### Public API and behaviour

- `from latch.evaluation import Components, CaseResult, run_case`.
- Supply six contract ports in `Components`: text layer, redactor, extractor,
  segmenter, classifier and engine. No worker, database, queue or object store is built.
- `await run_case(case, components, settings)` reads a document below
  `settings.evaluation.corpus_out`, checks its SHA-256 against the manifest, then runs
  render, redact/paint, extract, gate, segment/classify, and rules. The classifier runs
  in a thread as it does in production. The runner stops at the determination, not the
  user-facing report composer.
- Gate selection and timeline construction call `latch.jobs.logic`; they are not copied.
  The engine always receives `mode="evaluation"` and typed contract facts.
- `CaseResult.extraction` retains the unassisted model output. Only fields selected by
  the production gate are replaced from `truth_fields` in `assisted_extraction`.
  Confident mistakes are deliberately NOT corrected. Missing truth is an error,
  distinct from an explicit null for an absent optional field.
- `ASSESSMENT_DATE = 2026-09-30`, after the current corpus's latest agreement. It does
  not read today's date. New corpus dates after that will require a deliberate update.
- UUIDs are stable per case. `timings_ms` records elapsed milliseconds per attempted
  stage, including failures. `clauses` preserve ordinals for later label alignment.
- Errors return a safe code and `error_stage`, preserving earlier outputs. No exception
  messages, original page text or bytes are logged. Missing cassettes remain
  `cassette_missing`, with no live fallback. Cancellation propagates to the caller.
- Offline policy belongs to the supplied components: the runner does not construct or
  contact a model service, but a caller must not inject live ports into an offline run.

### Validation

- Evaluation tests: **26 passed** (25 runner cases plus the existing skeleton test).
  Cover port order, redacted inputs, gate threshold boundaries, raw versus assisted
  output, nullable answers, timeline dates, stable IDs, failures, file integrity,
  cancellation and compatibility with the current real rule engine.
- The manifest test reads all **120 committed records** using factory stubs and a
  **substituted golden fixture PDF** in a temporary directory. Only in-memory document
  hashes are adjusted to match that fixture. This checks orchestration/record
  compatibility; it is **not** extraction, OCR, classifier or legal accuracy evidence.
- Corpus tests: **41 passed**; no corpus source, manifest or oracle was changed.
- Whole-project Ruff check and format check passed.
- Whole-project mypy (`latch tests corpus`): **264 source files passed**.
- Import Linter: **3 contracts kept, 0 broken**.

Tests used the project `.venv` Python directly to retain optional dependency groups,
with `-X utf8`, `-p no:cacheprovider` and a separate ignored `.cache/` basetemp. Locked
extraction/privacy/legal dependencies and the locked lightweight sklearn/BM25 dependency
closure were installed locally; no dependency declaration or lock file changed.

Full-project limitations:

- Final non-DB/non-network suite: **924 passed, 8 skipped, 3 failed**, with 86
  DB/network-marked tests deselected. All three remaining failures are the Alembic
  encoding tests below. The existing classifier baseline tests also pass after the
  locked lightweight dependencies were installed (6 passed).
- The existing `tests/architecture/test_alembic_config.py` fails on this Windows GBK
  locale: Alembic explicitly reads `alembic.ini` with `encoding="locale"`, which fails
  on its Unicode comment even under Python's UTF-8 mode. Neither file was modified.
  Request: `docs/requests/2026-10-17-evaluation-to-db-alembic-windows-encoding.md`.
- The `make e2e-stub` equivalent was attempted. Its PostgreSQL setup failed with
  `ConnectionRefusedError` on the local test database. No Docker/make executable is
  currently on this shell's PATH. Upload-to-report integration is not verified.
- No paid/live model calls, real leases, commits, pushes or merges were made.

### Next

- P3.2: metrics and Markdown/JSON reports. Use raw `extraction` for model accuracy and
  confident-error scoring, and `determination` for assisted rule scoring. Do not turn
  a missing determination or failed case into a successful result. Never serialize
  the entire manifest/clauses into public reports; they may contain PII.
- P3.3: batch CLI, safe offline component selection and `make eval`. They are NOT
  implemented yet; `make eval` is still the existing placeholder.
- Actual corpus PDFs must be regenerated locally for real replay runs. The unit test's
  fixture substitution must not appear in the real harness. Recordings await P5.2.
- P3.4/P3.5: thresholds/baseline review, mutant tests and CI. Thresholds and baselines
  were not created or changed in P3.1. The CI gate also depends on the runner setup.
- Coordinate corpus coverage with P4: the existing request
  `2026-10-17-rulegen-to-corpus-covid-suspension-oracle` is still open. Current corpus
  expectations do not yet score the new COVID-suspension rule.

## 2026-10-17 — P3.2 metrics and reports

Based on the user's local P3.1 commit `728d36c`. P3.1 source is unchanged in this phase.

### Implemented

- `metrics.compute_metrics(results, confidence_threshold=..., tolerance_band_case_ids=...)`
  computes raw/assisted extraction accuracy for each of the six fields, confirmation
  gate precision/recall, confident-error rate, abstention, occlusion handling, rule
  outcome/version accuracy, false flags, breach recall, pipeline errors and coverage.
- All binomial rates retain numerator/denominator, point estimate and Wilson 95% CI.
  Zero observations is `None`/N/A, not a fabricated zero or perfect score. Failed
  cases count as wrong for accuracy/recall; missing output is never `not_assessed`.
  Coverage/errors accompany false-flag and gate rates so lack of output is visible.
- Scopes: pooled, all three tiers (including empty ones), source, era, the observed
  tier/source/era cross-product and per-rule 6x6 outcome confusion. Missing actual
  outcomes are separate counts, not added to a confusion-matrix class. Duplicate
  case IDs or duplicate actual rule IDs are rejected. Rules without independent gold
  expectations are explicitly listed as unscored.
- Clause labels align only through unique whitespace-normalised text. Corpus gold
  ordinals refer to its selected extra terms and are NOT the segmenter's full-lease
  ordinals. Ambiguous/unmatched clauses remain missing and reduce coverage/accuracy.
  `latch.classifier.metrics.category_report` and `risk_report` are reused. Actual risk
  labels determine operating-point precision/recall; original scores determine AUPRC.
  These corpus diagnostics do not replace the public human-labelled classifier test.
- Gate positives mean wrong model values, occlusion, or required absence. Pass the
  same confidence threshold to the metrics as to the runner. Source=user fields do
  not enter confident-model-error counts. Latency is attempted-stage milliseconds.
- `report.build_report(..., extraction_mode=..., stub_components=...)`, `to_json`,
  `to_markdown`, and `write_report(report, output_dir)` emit explicit-mode reports.
  Known stub IDs in outputs are also detected. Simulation warnings are prominent;
  there is no claim that a stub run measures a real model or passes a release gate.
- JSON includes every scope and safe per-case rows. Markdown includes CIs, per-tier
  fields, scope tables, per-rule confusion, tolerance and classifier diagnostics,
  attempt latencies and up to 20 worst cases. No document/lease text, raw field
  values, PII list, document path, exception messages or report-generation clock is
  exported. Malformed case/rule identifiers are hashed rather than rendered.

### Validation and limits

- **61 evaluation tests passed**: previous 26 plus 35 hand-computed metrics/report
  tests. Cover Wilson known values, exact denominators, missing/occluded/null fields,
  gate errors, rule versions/confusion, group scopes, alignment, empty input,
  simulated modes, privacy and repeatable JSON/Markdown output.
- Whole-project Ruff check/format, mypy (269 source files) and Import Linter (3 kept)
  passed. No dependency declarations or lock files changed.
- Non-DB/non-network suite: **959 passed, 8 skipped, 3 failed**, with 86 deselected.
  The only failures remain the same three Windows Alembic/GBK tests documented
  in P3.1. The e2e-stub equivalent was re-attempted and still fails at PostgreSQL
  connection setup; the database service is not running locally.
- `eval_out/p32-example/report.{md,json}` is a local gitignored format example using
  **three hand-built artificial results** (explicit stub mode), not an actual model
  run or baseline. It intentionally contains mistakes for verifying the arithmetic.
- Independent tolerance-band membership is not yet in the current corpus. The report
  displays that absence, with an API ready for the labels. Request:
  `docs/requests/2026-10-17-evaluation-to-corpus-tolerance-band-membership.md`.
- P3.3 CLI/batch wiring, P3.4 gate/thresholds/baseline and P3.5 CI are still pending.
  `make eval` is still the old placeholder. No live model call, commit, push or merge
  was made during this phase.

## 2026-10-17 — P3.3 offline batch harness and CLI

Based on the user's local P3.2 commit `caee1b0`. P3.1 runner and P3.2 metric definitions
are unchanged. No thresholds, baseline, CI configuration or other owner's code changed.

### Implemented

- `harness.load_manifest` validates the complete UTF-8 JSONL manifest and rejects empty,
  invalid or duplicate case records. `select_cases` supports all/CI. The latest phase
  plan's 120-case default takes precedence over the older evaluation plan's CI default;
  `--subset ci` / `EVAL_SUBSET=ci` selects the current 60 labelled CI cases.
- `evaluate` builds only the six public in-process ports. No worker, DB sessionmaker,
  queue or object store is built. Sequential per-case errors remain in denominators,
  later cases still run, and cancellation propagates.
- Reader and segmenter factories receive replay settings for their real implementations.
  The extractor alone receives the effective replay/stub mode. Privacy and rule engine
  are real. The classifier is the offline keywords diagnostic baseline, explicitly
  identified in report metadata; optional `--classifier stub` is also declared. No LLM
  classifier or downloading ONNX/embedding/NLI model is constructed (P6.2 pending).
- Auto mode uses strict replay for a nonempty model ID from normal settings (environment
  or `.env`) or `--model-id`. With an empty model ID, bootstrap uses the stub extractor
  and says so prominently. `--mode replay` requires an ID; `--mode stub` is explicit
  bootstrap. Incoming live/record extraction modes and API keys are replaced before
  factories run. Replay never retries with stub/live components. Model changes, missing
  or partial recordings fail visibly. Unknown prompt versions also fail, currently at
  prompt loading before cassette lookup. Real corpus recordings still await P5.2.
- `python -m latch.evaluation` writes UTF-8 Markdown/JSON and prints a headline table.
  Paths, mode, subset, model ID, cassette directory, classifier and independent tolerance
  label sidecar are selectable. Exit 0 means all selected cases completed; 1 means case
  errors (reports still written); 2 means input/settings/build/write error. This is not
  an accuracy gate or release approval. P3.4/P3.5 are still pending.
- Report metadata records manifest SHA, effective mode/reason, safe model/prompt IDs,
  samples/temperature, classifier mode, address-redaction setting, fixed assessment date,
  engine versions and pack SHA(s). No full settings, raw fields, PII, lease text or
  machine paths are exported. Report APIs remain compatible with P3.2 callers.
- Independent tolerance IDs are validated against the full manifest before subset
  intersection; invalid/duplicate/unknown labels fail rather than disappear. Absent
  labels remain N/A. No labels are inferred from tested engine outputs.
- `mk/evaluation.mk` now implements `eval` and `eval-full`, with replay environment mode.
  The uv command requests the locked PDF/privacy/evaluation groups in offline mode;
  dependencies must have been installed/cached during setup. Root Makefile untouched.
  `latch/evaluation/README.md` documents commands, inputs, modes and limits.

### Validation

- **90 evaluation tests passed** (previous 61 plus 29). New tests cover full manifest
  and CI counts, manifest integrity/duplicates, batch continuation/cancellation, safe
  factory settings, dotenv/live-key safety, explicit simulation, real replay ports with
  temporary artificial cassettes, missing/partial/model/prompt changes, sidecar validation,
  command output/status, report metadata and privacy. Sockets remain disabled in tests;
  a guard also fails if the live model factory is constructed. Test cassettes are scripted,
  temporary and never represented as genuine corpus model observations.
- Whole-project Ruff check/format: passed (347 Python files). Mypy `latch tests corpus`:
  **274 source files passed**. Import Linter: **3 contracts kept**.
- Corpus tests: **41 passed**. Corpus source/schema/manifest/oracle were not changed.
- Non-DB/non-network suite: **990 passed, 6 skipped, 3 failed, 86 deselected**. The three
  failures remain the same Alembic/Windows GBK tests documented above. No new failures.
- E2E-stub equivalent retried: 2 setup errors, both PostgreSQL `ConnectionRefusedError`.
  The local database is not running. This is not a verified upload-to-report E2E pass.
- GNU Make is unavailable in this shell, so the literal Make target was not executed.
  The actual Python entry point was exercised on the real locally generated PDFs for
  **120 all / 60 CI cases**, both with zero pipeline errors, explicit stub extractor and
  real other components. CLI/Make target presence is not a claim of a passing CI gate.

### Real local diagnostic run and outstanding integration

Generated local clean PDFs using the current generator with its default seed 7, writing
the regenerated manifest only to `corpus/out/p33-regenerated-manifest.jsonl`. All 120
validated records are identical to the committed manifest. Harness document SHA checks
pass. No committed answer key was overwritten. PDFs, page sidecars and reports stay ignored.

- Reports: `eval_out/p33-bootstrap/report.{md,json}` (all 120) and
  `eval_out/p33-ci/report.{md,json}` (60). These are bootstrap pipeline diagnostics,
  **not real model accuracy or a baseline**. The stub emits fixed golden-fixture values;
  poor or favourable resulting metrics must not be interpreted as actual performance.
- Real additional-term segmentation currently aligns **0/473** gold clauses by unique
  normalised exact text. Example `syn-000000-clean`: gold terms are contained in longer
  returned segments. This is an input/segmentation boundary issue, not evidence of zero
  classifier accuracy. It must be resolved before interpreting synthetic classifier scores.
  Request: `docs/requests/2026-10-17-evaluation-to-extraction-corpus-clause-alignment.md`.
- Independent tolerance-band membership and the COVID oracle coverage request remain
  open. The new COVID rule is explicitly unscored when the manifest lacks expectations.
- P5.2 needs real clean-tier recordings + matching model ID/prompt/samples/temperature.
  P6.2 needs the production ONNX classifier. P3.4 needs reviewed safety thresholds and
  the broken-rule regression tests; P3.5 adds CI after its dependencies are ready.
- No real lease, paid/live model call, automatic commit, push or merge in this phase.

## 2026-10-17 — P3.4 checker, negative controls and policy review draft

Based on the user's P3.3 commit `dd1f857`. **Implementation is prepared; activation is
pending two-person policy review, the real replay baseline, and required tier data.**
No active `thresholds.yaml` or `baseline.json` was created or replaced. No CI wiring.

### Implemented

- `gate.Policy` / `Threshold` validate supported metrics, scopes, fields, finite bounds,
  rates versus count units and regression limits. Unknown/duplicate mapping keys, empty
  policies and malformed/recursive YAML fail safely without echoing input. The on-disk
  `thresholds.proposed.yaml` is explicitly **draft**, following the plan's YAML numbers.
- `check_metrics` computes diagnostic threshold checks. `evaluate(report, policy, baseline)`
  is the complete quality decision: it also rejects draft policies, non-replay modes,
  declared stubs, missing model/run metadata, empty/inconsistent case sets, subset mismatch,
  pipeline errors and incomplete extraction/confirmation/rule coverage. Numeric diagnostics
  alone are not a release pass. Missing required observations fail instead of being skipped.
- Bounds are inclusive min/max. The draft interprets `all_tiers` as pooled + each of clean,
  scan and photo; explicit extraction scopes remain clean + scan. Empty tiers fail, so the
  complete proposed policy cannot activate before P4. These interpretations are stated for
  reviewers, not silently declared an agreed team decision. Photo extraction/classifier
  diagnostics remain report-only as in the plan.
- False-flag regression uses exact ratios of integer counts and **percentage points**:
  +0.5 pp at the boundary is allowed, without floating-point flapping; the absolute cap
  still applies. Wilson CIs remain displayed but are not decision criteria.
- Baseline candidates include exact rate counts, source master SHA, originating report hash,
  selected case IDs, manifest fingerprint, model/prompt/sampling, confidence threshold,
  classifier mode, address redaction and fixed assessment date. Context mismatch or missing
  baseline data fails regression checks. Pack/engine identifiers are recorded but may differ,
  because evaluating changes to those components is the purpose of regression checking.
- `baseline_candidate` refuses simulated/incomplete runs. The CLI requires a full commit
  SHA and a new `*.candidate.json`, writes exclusively, and cannot overwrite the active
  `baseline.json`. Review must verify Git ancestry and that the SHA really was evaluated;
  validating its text format does not constitute provenance or human approval.
- CLI `--gate`, `--thresholds`, `--baseline` writes separate `gate.json` / `gate.md`, prints
  the decision, and returns 1 for a failed check. Configuration errors return 2. Measurement
  reports stay separate. `--baseline-candidate` + `--source-commit` prepares review data only.
  The owned config adds `baseline_path`; `mk/evaluation.mk` adds opt-in `eval-gate` while
  preserving the P3.3 default diagnostic `make eval`. Active policy paths remain absent.
- Manifest fingerprints now normalise CRLF to LF, like pack hashes, so the same manifest
  can be compared between Windows and Linux. A regression test checks both newline styles.
- README documents modes and review requirements. Request:
  `docs/requests/2026-10-17-evaluation-safety-policy-review.md`. The shared decision record,
  actual safety files and other owners' code were not edited.

### Validation and evidence limits

- Final evaluation suite: **148 passed** (previous 90 + 58). Covers exact thresholds/pp,
  zero observations, per-tier/field failures, false flags hidden in a pooled score, stub
  and incomplete evidence, baseline context changes, safe file parsing, candidate overwrite
  protection, CLI pass/fail status and both negative-control rule tests. Passing command/
  baseline fixtures use explicit hand-built test reports; they are not real model evidence.
- Negative controls use all **60 committed CI cases**, golden fixture PDF substitution and
  declared controlled truth extraction. The **real engine** runs through the case runner.
  Healthy numeric controls pass; temporary `vic.bond.maximum.v3` tolerance `-50.00` fails
  false-flag checks, and delaying `vic.rent_increase.notice_period.v2` by one year fails
  rule-version checks. This v2 is actually covered in the CI corpus; bond v2 is not. The
  real pack, oracle, manifest and documents are unchanged. Stub provenance still blocks
  claiming that these controlled tests are a successful release/model evaluation.
- Whole-project Ruff check/format: passed (352 Python files); mypy `latch tests corpus`:
  **278 source files passed**; Import Linter: **3 contracts kept**.
- Broad non-DB/non-network suite before the final recursive-policy test: **1047 passed,
  6 skipped, 3 failed, 86 deselected**. All failures remain the three original Alembic/GBK
  architecture cases. The additional policy-parser test passes in the final evaluation suite.
- E2E-stub equivalent retried: **2 setup errors**, both PostgreSQL connection refused.
  GNU Make remains unavailable, so no claim that the literal Make targets ran locally.
- Actual CLI preview on the **60 generated clean CI PDFs** with explicit stub extraction:
  no pipeline errors; `gate.json` reports **FAIL**, policy status **draft**, exit **1**.
  Expected reasons include review pending, simulated/non-replay extraction, missing baseline,
  unmeasured scan/photo scopes and bad simulated scores. This is the correct refusal, not a
  production accuracy result. Local artifact: `eval_out/p34-gate-preview/gate.{md,json}`.

### Remaining activation work

Two people must review the policy values, inclusive boundaries and tier scope and record
the required shared decision. P5.2 must supply genuine model recordings and a real reviewed
master baseline; P4 must supply the required tier observations. The code will not fabricate
those inputs or promote the current bootstrap scores. P3.5 CI wiring remains separate.
The earlier clause-alignment, tolerance-band membership, COVID oracle and shared Windows
encoding requests remain open. No live call, real lease, commit, push or merge in P3.4.

## 2026-10-17 — P3.5 provenance checks and inert GitLab proposal

Based on the user's P3.4 commit `67d7cc9`. **Locally preparable code/tests are ready;
real CI activation is not complete.** Shared `.gitlab-ci.yml` remains unchanged and
does not include the proposed job. No active policy, baseline or model recording added.

### Implemented

- `provenance.verify_independent_params(settings, path)` requires exactly one valid
  `pack_fingerprint` header in the independent parameter key, matching the real engine's
  public `RuleEngine.rule_pack_sha`. It forces the public factory to real/test mode,
  validates the pack and rejects absent/stale/malformed key metadata or an empty/invalid
  pack. It never calls `determine`, copies legal values into the oracle, imports rulegen
  internals, or rewrites the answer key. Hashes share the producer/engine's LF normalisation.
  Matching metadata checks freshness/association, not legal correctness or oracle coverage.
- `verify_generated_manifest(expected, generated)` compares every validated record by
  case ID: truth, expected rules, tier, CI membership, PII labels and document hashes.
  Order/newline-only differences are allowed; changed answers/missing records fail. No
  committed file is overwritten. Actual PDF bytes still pass the existing runner SHA check.
- `python -m latch.evaluation.provenance check` and `compare-manifests` return safe JSON
  metadata on success, a safe error code and exit 2 on failure. No full settings, exception
  messages, legal parameter values or document contents are logged.
- Owned Make targets: `eval-provenance` and `eval-ci`. The latter sequences preflight,
  both slow broken-rule controls, local corpus generation with a manifest under ignored
  `corpus/out/`, generated/committed comparison, then **make eval with strict replay,
  CI subset and --gate**. Any error stops it. No stub fallback, new baseline or golden
  answer-key rewrite. The current generator is clean-only; future P4 generation must
  reproduce the full committed tier set, or the comparison deliberately fails.
- `latch/evaluation/ci/eval-gate.proposed.yml` is an inert review artifact. It references
  current root templates/stage, pins a Docker runner tag, installs locked lightweight
  groups/OCR tools during setup, runs `make eval-ci`, explicitly disallows failure and
  retains any existing `eval_out/ci/` artifacts on failure. Evaluation uses an offline uv
  cache and local/replay components; no model key, weight fetch or server is needed.
- The proposed job would run automatically only when both `LATCH_DOCKER_RUNNER=1` and
  `LATCH_EVAL_GATE_READY=1` are set. Otherwise it never runs; an absent job is not evidence
  of quality. Inclusion plus readiness variables require human review/prerequisites.
  Request: `docs/requests/2026-10-17-evaluation-to-ci-gate-activation.md`. No project
  variable, runner, root CI file, policy or remote setting was changed.

### Validation

- Evaluation suite: **166 passed** (previous 148 + 18). Freshness controls detect a pack
  content change, malformed/duplicate/missing fingerprints, empty pack and unsafe component
  errors; Windows/Linux pack line endings agree. Generated truth/hash/tier/CI/membership
  changes fail comparison, while ordering/newlines preserve it. YAML/static entry tests
  verify the proposed blocking conditions and references against the actual root config.
- Whole-project Ruff check/format: **355 Python files passed**. Mypy `latch tests corpus`:
  **281 source files passed**. Import Linter: **3 contracts kept**.
- Corpus tests: **41 passed**. No corpus/rulegen/rules/manifest source changed.
- Non-DB/non-network suite: **1066 passed, 6 skipped, 3 failed, 86 deselected**. Only the
  original three Alembic/GBK architecture cases still fail. E2E-stub retried: **2 setup
  errors**, both PostgreSQL connection refused (no local service).
- Actual public-factory preflight passed: independent key and current pack both report
  `365926d8e7fdd02612fcc3147b0e89d9f52a9c963e5ed60475501d8f0a815034`.
- Actual generator wrote only ignored outputs and `corpus/out/ci-regenerated-manifest.jsonl`;
  the comparison verified **all 120 records** against the committed manifest unchanged.
- Actual strict replay/gate entry returned **exit 2: replay_requires_model_id**, as expected
  before P5.2's recorded model ID is configured. It did not run a stub as a substitute.
  No claim of a passing real model evaluation or CI pipeline.
- GNU Make/Docker remain unavailable locally. Python equivalents and static YAML contracts
  were checked; literal `make eval-ci`, GitLab CI lint, runner registration/project variables
  and an actual MR pipeline were **not** exercised. The existing P1 notes still mark P1.1
  unfinished; remote runner state has not been queried and needs the CI owner's verification.

### Handover / remaining work

P3.1/P3.2/P3.3 core implementation and P3.4/P3.5 preparations are now locally tested.
Formal quality/CI activation remains dependent on the two-person P3.4 policy review,
genuine replay recordings + reviewed master baseline, P4's required tiers, and verified
P1 Docker CI capacity. The active pipeline/default diagnostic command is not a validated
release gate. Production classifier integration still requires P6; current classification
is explicitly the keywords diagnostic baseline. Earlier clause alignment, independent
tolerance membership and COVID oracle coverage requests remain open. No teammate message,
real lease, live model call, automatic commit, push or merge was made in this phase.

## 2026-10-18 — make targets restored; tier counts

- `mk/evaluation.mk` had been overwritten by an older copy (only `eval-sidecars` and the
  Phase 0 `eval` placeholder were left). Restored `eval`, `eval-full`, `eval-gate`,
  `eval-provenance` and `eval-ci` as documented in `latch/evaluation/README.md`
  (`test_ci_proposal.py` checks `eval-ci`).
- The P4 manifest has 360 records (120 leases x clean/scan/photo; CI = 60 per tier). Tests now
  check those counts per tier; the broken-rule controls use the 60 clean CI leases (every case
  gets the same golden PDF, so the other tiers only repeated them). README counts updated.
- With a live `.env` (`MODEL_ID=claude-cli:...`), `make eval` selects strict replay and reports
  `cassette_missing`; use `make eval EVAL_ARGS="--mode stub"` for the bootstrap diagnostic.

## 2026-10-21 — D32 lease facts (synthetic-lease evaluation step 3)
- Recorded cassettes are extract_v1: `record.RECORDED_PROMPT_VERSION` pins replay to it. Use
  `LATCH_EXTRACTION__PROMPT_VERSION=extract_v1` to replay; a v2 eval needs a new recording.

## 2026-10-22 — external 80-lease re-run with extract_v2 (D32)
Scratch harness only (not in the repo): 30 PDF + 50 DOCX synthetic leases, claude-cli Sonnet 5.5,
3 samples, classify_v2, assessment date 2026-10-20. Also picks up the structured segmentation
and concern codes merged to master since the first run, so not every change below is D32.
- Expected issues caught by a rule: 6 -> 17 (not_lodged 4, bond.maximum with pet/second/key
  bonds 3, term_notice 4). Missed: 5 -> 1 (D06 entry clause labelled ok by the classifier).
- Extra rule breaches not in the answer key: 8. Five are real (bond itself over the cap in
  D01, T01, T02, T03; an "amenities bond" in T10). T06 and T19 count a conditional bond
  (repainting / restoration for modifications) as security: debatable.
- vic.rent.advance: the two answer-key cases (L001, L012) are dated after 2025-11-25, where v4
  is disabled, so not assessed. D01 shows a modelling gap: the template uses `rent_period`
  (how rent is quoted) for s 41's "payable weekly", so rent quoted weekly but paid monthly gets
  the 2-week limit instead of 1 month. Fixing it needs a payment-frequency field.
