# Offline evaluation (P3.3 / P3.4 / P3.5 preparation)

Run from the repository root. No database, queue, object store or model API is needed.
Default commands produce **diagnostics**. The opt-in quality checker is implemented;
its active policy and genuine replay baseline still await review/data (see below).

## Local inputs

Install the locked `extraction`, `privacy`, `evaluation` and `corpus` dependency groups
during setup. The corpus group is needed only for generating the PDFs. Do not install
dependencies or download models during an offline evaluation run.

The manifest is committed; generated PDFs are gitignored. To prepare the current clean
tier without overwriting the committed answer key:

```sh
uv run --locked --group corpus --group extraction --group privacy python -m corpus.generate --out corpus/out --manifest corpus/out/regenerated-manifest.jsonl
```

The harness uses **corpus/manifest.jsonl**, verifies every selected PDF's SHA-256, and
reports missing or mismatched documents as case errors. It never generates documents or
rewrites an answer key. Follow the corpus owner's regeneration instructions when tiers
change; the clean-tier command above is for the current generator.

## Commands

```sh
make eval                   # all records (currently 360: 120 leases x clean/scan/photo)
make eval EVAL_SUBSET=ci    # labelled CI subset (currently 180: 60 leases x 3 tiers)
make eval-full              # explicitly all records
```

The Make targets resolve locked PDF/paint dependencies from the local uv cache only.
Missing cached dependencies fail instead of downloading them. They need GNU Make and
Bash. In PowerShell, after installing the dependency groups, use the equivalent entry:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m latch.evaluation
.\.venv\Scripts\python.exe -X utf8 -m latch.evaluation --subset ci --out eval_out/ci
```

`--manifest`, `--corpus-out`, `--out`, `--model-id` and `--cassette-dir` override paths
or model selection. Reports are UTF-8 `report.json` and `report.md`; only the headline
table is written to stdout. `--help` lists the options.

## Extraction and classifier selection

- Standard `Settings` environment and `.env` values are read. `--mode auto` is the default.
  An empty extraction model ID selects the **stub extractor**, clearly identified in both
  reports. The reader, redactor, segmenter and rules engine still run for real. Stub
  outputs cannot establish model or legal accuracy, irrespective of the resulting scores.
- A nonempty `LATCH_EXTRACTION__MODEL_ID` or `--model-id` selects **strict replay**.
  Missing recordings, including after model changes, are retained as `cassette_missing`;
  no case retries with a stub or a live API. Partial recording sets remain partial failures.
- `--mode replay` also requires a model ID. `--mode stub` explicitly requests bootstrap
  diagnostics even if a model is configured. There is no live/record CLI mode. Incoming
  live/record settings and model keys are replaced before building component factories.
- The classifier defaults to the offline **keywords** baseline, explicitly recorded in
  metadata. `--classifier stub` is available for diagnostics. No model weights are fetched
  and no LLM classifier is constructed. ONNX production evaluation awaits P6.2.
- P5.2 must supply the clean-tier recordings and matching model ID, prompt version,
  sample count and temperature. Existing example cassettes alone do not measure the corpus.

No full settings, keys, URLs, machine paths, lease text, raw values or PII lists appear
in reports. Metadata contains the manifest fingerprint, model/prompt identifiers,
selection reason, classifier mode, redaction setting, fixed assessment date and rule
pack/engine identifiers. Recorded latencies are in milliseconds and naturally vary.

`--tolerance-band-ids path.json` accepts an independent JSON list of case IDs. The entire
list is validated against the manifest before intersecting the selected subset. No label
file means N/A, not zero false flags. Duplicate and unknown IDs fail input validation.

Exit codes: **0** = every selected case completed; **1** = case errors (reports are still
written); **2** = invalid inputs/settings, unavailable components or report write failure.
Exit 0 does **not** mean accuracy thresholds passed. No thresholds/baseline are changed.

## Quality checks and review (P3.4)

`gate.py` separates diagnostic numeric checks from the complete quality decision.
`gate.evaluate(report, policy, baseline)` additionally requires a reviewed policy,
replay mode, no declared stubs, matching case/subset metadata, no pipeline errors and
complete extraction/gate/rule coverage. Empty required scopes fail as unmeasured.

`thresholds.proposed.yaml` is a **draft**, not the active `thresholds.yaml`. It copies
the plan's proposed values. Human reviewers must confirm:

- Bounds are **inclusive** (`max: 0.02` means <= 2%; `min: 0.90` means >= 90%). The
  plan's prose uses strict less/greater wording; this draft follows its min/max example.
- `all_tiers` means pooled **and each of clean/scan/photo separately**. A missing required
  tier fails; it cannot be silently dropped or hidden in the pooled result. This makes
  P4 data a prerequisite to activating the full policy.
- Extraction accuracy gates rent, bond and agreement date on clean + scan; photo
  extraction and corpus classifier diagnostics remain report-only as in the plan.
- A false-flag increase of at most **0.5 percentage points** is allowed against the same
  baseline context, in addition to the absolute cap. Comparisons use exact count ratios.
- Two people review the thresholds/baseline; the selected extraction tiers also require
  the shared decision record described in `docs/plans/evaluation.md`.

To inspect the current **expected failure**, without changing any policy or baseline:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m latch.evaluation --mode stub --subset ci --gate --thresholds latch/evaluation/thresholds.proposed.yaml --out eval_out/gate-preview
```

The measurement report is still written. Separate `gate.json` / `gate.md` explain
why the draft, simulated extractor, missing baseline and absent tiers cannot pass.
Exit 1 is expected. `make eval-gate` uses the active policy paths and fails when they
are absent; it is not wired into CI yet. `make eval` retains its P3.3 diagnostic default.

Once P5.2 provides genuine recordings, a model ID and complete replay evidence from
the reviewed **master** commit, a person can prepare a baseline candidate:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m latch.evaluation --mode replay --subset ci --baseline-candidate eval_out/baseline.candidate.json --source-commit FULL_MASTER_COMMIT_SHA
```

The command rejects incomplete/simulated runs, requires a full 40-character SHA and
an output name ending in `.candidate.json`, and refuses to overwrite an existing
candidate. It never writes `latch/evaluation/baseline.json`. Review must verify that
the supplied SHA really is the evaluated master revision; supplying text is not approval.
There is no real baseline in this phase because genuine corpus model recordings do
not yet exist. No bootstrap score is promoted to baseline evidence.

Baseline context pins the normalised manifest SHA, selected case IDs/subset, model,
prompt, samples, temperature, confidence threshold, classifier mode, address redaction
and assessment date. A changed context requires a new reviewed baseline. Rule-pack
and engine identifiers are recorded but may change, so actual code regressions can be
compared. The manifest hash normalises CRLF to LF to survive Windows/Linux checkouts.

With reviewed `thresholds.yaml` and `baseline.json` in place:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m latch.evaluation --mode replay --subset ci --gate
```

Exit 0 with `--gate` means all configured checks/prerequisites passed; exit 1 means
a failed check; exit 2 means invalid/missing configuration or an output error. Missing
recordings never call an API. CI wiring is P3.5 and still pending.

## Source checks and inert CI proposal (P3.5)

```powershell
.\.venv\Scripts\python.exe -X utf8 -m latch.evaluation.provenance check
.\.venv\Scripts\python.exe -X utf8 -m latch.evaluation.provenance compare-manifests --generated corpus/out/ci-regenerated-manifest.jsonl
```

The first check compares the one valid `pack_fingerprint` header in the committed
`rulegen/out/independent_params.yaml` with the real engine's public `rule_pack_sha`.
It does not derive expected legal values from the engine or regenerate the key. A
missing/stale header, invalid pack or empty pack fails. This checks **freshness**, not
legal correctness or complete oracle coverage. The COVID oracle request remains open.

The second check compares every validated generated record against the committed
manifest, including truth, expected rules, tiers, CI flags and document hashes. Record
order/newline differences are allowed; changed answers or missing cases fail. Actual
document bytes are separately checked by the case runner. No committed key is overwritten.

Owned Make targets:

- `make eval-provenance`: the independent-key freshness preflight.
- `make eval-ci`: sequentially run preflight, both slow broken-rule controls, regenerate
  PDFs with a manifest under ignored `corpus/out/`, compare it to the committed key,
  then call `make eval` with `--mode replay --subset ci --gate`. Any failure stops it.
  It never writes a baseline or falls back to stub extraction. The current default
  generator is clean-only; P4 changes must make regeneration reproduce all committed tiers.

`latch/evaluation/ci/eval-gate.proposed.yml` is an **inert review artifact**. The shared
root `.gitlab-ci.yml` does not include it. It references the existing `.python` and
`.docker_runner` templates, sets `tags: [docker]`, explicitly disallows failure, and
uploads any existing `eval_out/ci/` artifacts even on failure. Setup installs only
locked lightweight dependencies and OCR tools; all model execution is offline.

Before inclusion/activation, two reviewers and the CI owner must verify P1.1's actual
Docker executor/runner, reviewed thresholds/baseline, genuine P5.2 recordings, required
P4 tiers and the currently supported classifier mode. This proposal uses the existing
offline keywords diagnostic baseline; production ONNX/LLM integration needs the P6
decision/implementation and matching baseline context. No classifier weights are fetched.

The proposed job additionally requires both project variables `LATCH_DOCKER_RUNNER=1`
and `LATCH_EVAL_GATE_READY=1`; otherwise it never runs. Set READY only after the review
and prerequisites; setting a string does not itself approve anything. Configure the
recorded model ID matching the reviewed baseline through `LATCH_EXTRACTION__MODEL_ID`.
No model API key is required. An absent job is not evidence that the quality gate passed.

Local tests parse the YAML, verify references to the current root templates and check
the intended blocking/offline entry. They do not replace GitLab CI lint, an actual MR
pipeline or a real Docker runner. GNU Make is absent in this local environment, so the
Python entry points were exercised separately; literal Make/CI execution is unverified.
Activation request: `docs/requests/2026-10-17-evaluation-to-ci-gate-activation.md`.
