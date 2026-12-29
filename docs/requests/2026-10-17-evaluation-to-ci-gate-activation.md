# P3.5: reviewed GitLab evaluation gate activation

**From:** evaluation · **To:** CI owner + two reviewers · **Date:** 2026-10-17

## Prepared artifacts

- `latch/evaluation/ci/eval-gate.proposed.yml`: inert job proposal; not included today.
- `mk/evaluation.mk:eval-ci`: preflight, slow rule-regression controls, ignored local
  corpus regeneration, full generated/committed manifest comparison, then strict replay
  `make eval` with `--gate`. Failure at any step is blocking; no baseline rewrite.
- `latch/evaluation/provenance.py` and its tests: the independent key's recorded
  fingerprint must match the real engine's public pack SHA. No legal value comes from
  the engine to produce expected answers; this verifies association/freshness only.

The actual `.gitlab-ci.yml` was not edited. Its header and
`docs/phase-notes/tests.md` identify it as shared and needing two approvals. The P3.5
implementation plan also makes actual CI activation conditional on P1.1. The local
P1 notes still say the Docker runner is unfinished; remote registration/variables have
not been inspected in this session, so the CI owner must verify the live state.

## Before including the job

1. Verify an actual Docker-executor runner tagged `docker` is registered and works;
   shell-executor runners ignore `image`/`services` (current D20/D22 limitation).
2. Complete the P3.4 policy review and actual `thresholds.yaml`/`baseline.json` using
   genuine master replay evidence. The proposed policy's required tiers need P4 data;
   the independent key/committed manifest/generated PDFs must be consistent.
3. P5.2 supplies matching recorded model/prompt/sample/temperature keys. The current
   extractor bootstrap cannot pass or be promoted to a baseline.
4. Confirm classifier mode. The present harness supports offline keywords diagnostics;
   P6 production ONNX/LLM integration is not implemented here or disguised as measured.
5. Review/lint the job in GitLab against the current root templates and run a genuine
   MR pipeline before making it a required check. Static local YAML tests are insufficient.

## Concrete root include proposal (after review)

Add this top-level include to the shared root configuration:

```yaml
include:
  - local: latch/evaluation/ci/eval-gate.proposed.yml
```

The job references existing `.python` / `.docker_runner` templates and the `test` stage.
It is automatic and blocking only when **both** `LATCH_DOCKER_RUNNER=1` and
`LATCH_EVAL_GATE_READY=1` are set in project CI/CD variables. Until then its final rule
is `when: never`. It has `allow_failure: false` and uses `make eval-ci`, not the diagnostic
default alone. Neither adding an include nor setting READY substitutes for two reviews.

Pin `LATCH_EXTRACTION__MODEL_ID` to the reviewed recorded ID, without an API key.
Review the actual runner/package image and OCR setup. The job caches through the
existing template, has a 10-minute timeout, and retains any generated `eval_out/ci/`
reports for a week even on failure. Setup may fetch locked packages/OS tools; evaluation
uses local PDF inputs, replay cassettes, keyword classification and an offline uv cache.

## Acceptance

- A real MR pipeline runs the job with genuine recordings and the approved policy/baseline.
- The unmodified measured components pass; both deliberately broken-rule controls detect
  their respective regressions. A stale independent-key fingerprint fails before evaluation.
- Missing recordings, required observations or baseline/context changes cannot silently
  turn into stub results or a green gate. Reports contain no lease text, PII or raw values.
- Known COVID-oracle coverage, tolerance labels and clause-alignment requests remain
  separate; a matching fingerprint is not proof that those tasks are complete.
