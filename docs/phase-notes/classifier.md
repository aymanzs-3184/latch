# phase-notes/classifier.md — handover

## 2026-10-08 — keyword tagger for production

- `latch/classifier/keywords.py`: `KeywordClassifier`, a rule-based `ClauseClassifier`
  (`LATCH_CLASSIFIER__MODE=keywords`). Hand-written regexes, no learned weights;
  `model_id = keywords-v1@<sha12 of the pattern table>`, so stored labels say what made them.
- Why: prod refuses to start while any wired component is a stub, and the encoder cannot be
  trained until the ~280 human-written clauses in ANNOTATION.md exist. With
  `LATCH_RULES__MODE=real`, `LATCH_EXTRACTION__MODE=live` and `LATCH_CLASSIFIER__MODE=keywords`,
  `stub_names(build_deps(...))` is empty.
- Conservative by design: `review` only when one of a short list of question-worthy patterns
  matches (professional cleaning, entry without notice, keeping the whole bond, a fee with an
  amount, all remaining rent, unlimited discretion, every repair regardless of cause).
  A "no fee / no charge" sentence is never flagged.
- Tests (`tests/test_keywords.py`) use the 14 AI-written examples in `labels.yaml` plus a few
  common clauses. That is a smoke test, **not** an accuracy figure; no metrics are claimed.
- Default mode stays `stub` (factory convention). Nothing about the baseline/ONNX plan changed:
  once real annotations exist, train, export, add `onnx` mode, and switch prod over.

## 2026-10-08 — zero-shot NLI classifier (no training data)

- `latch/classifier/nli.py`: `NliClassifier` (`LATCH_CLASSIFIER__MODE=nli`) scores each clause
  against the plain statements in `nli_statements.yaml` with `cross-encoder/nli-deberta-v3-base`
  (the model rulegen's V10 already uses). Category = best category statement; `review` when any
  review statement reaches the threshold (default 0.8, `review_threshold` overrides).
  `HybridClassifier` (`mode=hybrid`) keeps NLI's category and flags when NLI **or** keywords do.
- No training, so the 280-clause plan is replaced by a **test set only**:
  `latch/classifier/data/public/test-clauses.jsonl`: 70 real clauses that Claude collected
  from public NSW/VIC leases, agency terms and regulator pages (`source: public`, new in
  `dataset.py`; source URL in `notes`). Labels are Claude's draft (see below) until a person
  checks them: `data/public/FILLING.md`. Score it with
  `python -m latch.classifier.compare_zero_shot latch/classifier/data/public/test-clauses.jsonl`.
- Statements were chosen on AI-written dev clauses only (corpus bank + labels.yaml), never the
  test set. Speed: ~0.5 s per clause on a laptop CPU (~15 s for a 30-clause lease).
- Deploying `nli`/`hybrid` needs `sentence-transformers` (+ torch) in the production image; today
  it is only in the `rulegen`/`retrieval` groups. That is a `pyproject.toml` change (two
  approvals), or an ONNX export later. Until then prod stays on `keywords`.
- 2026-10-08, later: Claude labelled the 70 clauses at Tom's request (`author: claude`,
  `human_verified: false`; score them with `--include-ai-labels`, which prints a caveat). Split
  dev 38 / test 32; keywords v2 and nli_statements v2 (threshold 0.9) were tuned on dev only,
  and hybrid now takes the keyword category when a topic word matches. Held-out results and
  before/after table: `docs/phase-notes/classifier-results.md`. Production stays `keywords`.
- 2026-10-08, llm + embed: `llm.py` (`mode=llm`, one OpenAI call per lease, cassettes in
  `data/llm_cassettes/`, keyword fallback on any failure; model/key default to the extraction
  settings). `embed.py` + `train_embed.py` (`mode=embed`: all-MiniLM-L6-v2 embeddings + LR,
  pinned joblib artefact). `draft_labels.py` drafts labels with the llm classifier
  (`author: llm-draft`). Training pool: `data/public/train-clauses.jsonl`, 199 real clauses
  (La Trobe/UniLodge and Federation Uni student accommodation, QLD Form 18a), auto-split and
  de-duplicated against the test file. Results: `classifier-results.md`. Total OpenAI spend
  today ~10 US cents. Prod: `llm` is the most accurate and the cheapest to deploy (no torch);
  `keywords` stays the free fallback.
- 2026-10-08, fine-tuning: `finetune.py` + `train_finetune.py` (`mode=finetune`, the plan's
  ClauseModel on MiniLM, 3 seeds, 5% false-flag budget on validation, fixed before training).
  Underperformed the frozen-encoder `embed` model on the test half (macro-F1 0.49 ± 0.10 vs 0.76);
  see `classifier-results.md`. Bundles (~90 MB) are not committed.

## 2026-10-18 — P6 implementation and explicit human dependencies

- `predict.py`: real `onnx` factory route, Optimum-exported sentence encoder + NumPy LR
  heads; byte-verified manifest covers weights, tokenizer, metadata/threshold. CPU batches
  of 16, deterministic session, no training imports; model ID includes the bundle pin.
- `export.py`: mean-pooling embed export, <1e-3 logit/probability parity plus identical
  category/risk predictions on supplied validation texts; atomic publish after parity.
  This implements the plan's embed option, not fine-tuned export. Test-only random BERT
  exercises actual Optimum/ORT with no downloaded model weights.
- `annotate.py`: blind human CLI with explicit confirmation, checkpoint/resume, separate
  output and independent second-annotator answers. It does not generate annotations.
- `calibrate.py`: human-only development threshold evidence at the existing 2% false-flag
  budget; records hashes and held-out IDs, never scores test. New embed artefacts retain
  training IDs; calibration refuses unknown provenance or public-set training overlap.
  `train_embed --input ... --no-public-dev` supports keeping those public rows unseen.
- Escano selected **LLM with keywords fallback** in the conversation. Configuration and
  human follow-up: `latch/classifier/PRODUCTION.md`. No development defaults changed.
  Shared decision-log request: `docs/requests/2026-10-18-classifier-to-shared-p6-production-choice.md`.
- Added failing regression tests for null/duplicate/unknown LLM labels before hardening
  fallback; corrupt JSON/cassettes now also fall back to keywords.
- Validation: final classifier/config/contracts run **172 passed, 2 deselected** (`not db
  and not network and not slow`, offline, UTF-8). 36 classifier Python source files pass
  mypy (`--follow-imports=silent`); repository-source Ruff check/format pass (355 files;
  local dependency/cache directories excluded); import-linter: 3 contracts kept, 0 broken.
- Broader run including architecture: **195 passed, 3 failed, 4 deselected**. The three
  failures are untouched Alembic config tests reading UTF-8 through Windows GBK locale
  (`encoding="locale"`), which PYTHONUTF8 does not override. An earlier run also attempted
  the existing slow NLI test without cached real weights; final offline runs exclude it.
  Full `make check` and DB `make e2e-stub` are not claimed (make/docker/Postgres unavailable).
- **Not complete:** P6.1 public labels 0/70 checked, handwritten slots 0/280 filled; no
  human-calibrated threshold or final human-gold test metrics. No trained weights in ZIP,
  no live endpoint/key check, Fly latency measurement, deployment, remote update or merge.
  The 280-vs-20%-second-annotation wording difference is called out in PRODUCTION.md.

### Later 2026-10-18 — Fubin-confirmed public annotation snapshot

- Adopted the user's approved 70-record public label file: `author: Fubin`,
  `human_verified: true` for all records. This supersedes the earlier 0/70 status above.
  It records the user's explicit confirmation, not independent blind annotation or
  second-annotator agreement. Original clause text and public source citations remain.
- No held-out model scoring was performed as part of this data update. The 280 handwritten
  slots, independent second annotations, threshold calibration, real-model evaluation
  and deployment/integration checks remain outstanding.
- Data validation: 70 schema-valid records, 70 loaded without pending labels; the current
  stratified public split is 38 development / 32 test. Dataset/embed regression:
  **15 passed**. Annotation snapshot `data_sha`:
  `1e2aafc1938524ed879807e040e86696bd46beaa4e12a5138fd13ecd6b6c02bb`.

### Later 2026-10-18 — executed local P6 calibration and benchmark

- Added `local_benchmark.py`: training/public duplicate audit, real embed training,
  Optimum export, ONNX-path dev calibration, checksum-frozen state and one-time test scoring.
  Added controls tests for metric counts, Wilson intervals, leakage and frozen-state drift.
- Downloaded MiniLM revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`; fitted heads on
  199 draft-labelled training clauses (all unverified), excluding all 70 public rows.
- Calibration: 38 development rows; threshold **0.6108586486361781** under the existing
  2% false-flag budget. With only 20 reference-ok development rows, any false flag is 5%,
  so zero false flags are required. The resulting review recall is **zero**.
- Frozen test: 32 rows, ONNX accuracy 22/32, macro-F1 0.700, false flags 0/18,
  **reviews detected 0/14**. Keywords accuracy 27/32, macro-F1 0.813, false flags 0/18,
  reviews detected 5/14. Neither model nor threshold was retuned against those results.
- Historical audit: 13 current test IDs were in a prior public development split used
  for keyword tuning; reference labels are user-approved rather than independently blind
  gold. The benchmark is local evidence with explicit limitations, not clean production
  acceptance. Do not recommend the learned review detector on its zero-false-flag figure.
- Full report/evidence: `latch/classifier/results/P6_LOCAL_EVALUATION_2026-10-18.md` and
  `p6-local-2026-10-18.json`. Actual weights stay in ignored local cache, outside Git.
- Live LLM evaluation remains pending endpoint/model configuration. Independent labels,
  280 handwritten slots, target-host latency and full integration checks remain pending.
- Final related regression: **178 passed, 2 deselected**. The previous dataset-status
  test assumed all public rows remained unverified; it now asserts the Fubin-approved
  snapshot, while separate tests continue to reject unverified labels. Classifier Ruff
  checks/format pass; mypy passes for 38 source files; import-linter keeps all 3 contracts.

## 2026-10-18 — llm mode through the Claude CLI (`claude_cli.py`)

The P6 choice (llm, keywords fallback) had no client on a machine without an OpenAI-compatible
key. `ClaudeCliChat` implements `ChatClient` with `claude -p` (no tools, no MCP, no session,
empty temp cwd, `SCHEMA` as `--json-schema`) and answers in the Chat Completions shape, so
cassettes, the strict label checks and the keyword fallback are unchanged. `build_llm` picks it
when the model id (`LATCH_CLASSIFIER__LLM_MODEL`, else the extraction model) starts with
`claude-cli:`; `llm_offline=True` still means cassettes only. Any CLI failure raises
`ValueError` → keyword fallback. Live check: a 14-clause lease labelled in ~5 s, label
`model_id` `llm-claude-cli:claude-sonnet-5-5@classify_v1`. Tests: `tests/test_claude_cli.py`.

## 2026-10-21 — concern codes and `classify_v2` (contract 1.4.0, D30)

A review label now says *why* through `ClauseLabel.concern`: one of 24 `ConcernCode`s, or None.
It is only allowed on `review` labels, and the contract rejects it on `ok`. `llm.py` sends
`classify_v2`. That prompt has a concern list, "ok, not review" counter-examples (24 h entry
notice, a bare bond line, a clause that restates the law, a lone heading), and a note that
leases are usually Victorian. The schema allows each code or `"none"`. A missing, unknown or
non-string concern becomes None, and the label is kept. A concern on an `ok` label is dropped.
`store.py` saves the concern in the new nullable `clause_labels.concern` column (migration
`clauses_0002`; run `alembic upgrade heads`). In rules, `review.py` uses the concern's severity
and `review_message_key` (`clause.concern.<code>.review`, or the category key when there is no
concern). The en.yaml wording for concerns is AI-drafted and still needs a human review.

Results on the 80 external leases (extraction replayed, about 80 new Sonnet calls):

| | classify_v1 | classify_v2 |
|---|---|---|
| expected issues caught | 172/172 | 171/172 |
| classifier flags | 232 | 224 |
| with a concern | 0 | 200 (89%) |
| generic `clause.other.review` | 57 (25%) | 5 (2%) |
| extra LLM flags (bundle 1 / 2 / 3) | 5 / 3 / 55 | 1 / 2 / 55 |
| severity high / medium / low | 0 / 119 / 113 | 51 / 137 / 36 |

The one "miss" is D06-1, "entry with only 24 hours' written notice", which is now labelled
`entry/ok`. This is the C4 false positive that the evaluation asked us to fix: 24 hours' written
notice is the usual Victorian rule, so the answer key's planted issue is lawful as written.
Bundle 3's 55 extras did not change. Retrieval in the prompt (the other half of step 2) is not
done yet.

### Later 2026-10-21 — retrieval deferred; keyword fallback improved (D31)

- Retrieval of Act sections into the prompt is **not done**, on purpose. See D31: v2 already
  fixes the false flags it was meant to fix, and `legal_chunks` is empty.
- `keywords.py`: new review patterns from the external leases' misses: waivers, arbitration,
  forum or governing law outside Victoria, legal costs, indemnities, non-refundable or unlodged
  bonds, extra deposits, lock changes, cameras, % late fees, fines, cheques or cash only, payment
  surcharges, rent upfront, rent increases more often than yearly or on short notice, "as is",
  structural repairs, insurance, curfews, no pets, unmetered water, automatic renewal.
  "Professional clean" now needs a requirement or a charge, because condition notes were being
  flagged. Curly apostrophes are straightened before matching. "No extra pet bond" counts as a
  no-charge statement. The model id hash changes with the patterns, as designed.
- Numbers (`kw_eval.py`, scratchpad):

  | | before | after |
  |---|---|---|
  | external issues found | 19/172 | 113/172 (tuned on these, so optimistic) |
  | false flags on clauses v2 called ok | 4/1010 | 0/1010 |
  | public test: reviews / false flags | 17/32, 1/38 | 17/32, 1/38 |
  | public train: false flags | — | 2/143 (both from older patterns) |

  The new patterns don't find any more of the public (NSW-style) review clauses, so on unseen
  data the gain is unproven.
- Report: `compose.py` adds `scope.not_checked.keyword_classifier` to `not_checked` whenever a
  label's `model_id` starts with `keywords` (`KEYWORD_MODEL_ID_PREFIX`; a string because report
  must not import classifier). In production (`mode=llm`) this means the model call failed.
