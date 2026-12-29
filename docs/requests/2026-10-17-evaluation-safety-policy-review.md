# P3.4: quality policy review and genuine baseline prerequisites

**From:** evaluation · **To:** two team reviewers · **Date:** 2026-10-17

## Reviewable implementation

`latch/evaluation/gate.py`, the CLI `--gate` / `--baseline-candidate` paths and
`mk/evaluation.mk:eval-gate` are prepared. No active `thresholds.yaml` or `baseline.json`
was created. The proposed policy is `latch/evaluation/thresholds.proposed.yaml` and
its status is explicitly `draft`. A draft can compute checks but can never pass.

The requirement comes from `docs/plans/IMPLEMENTATION_PHASES.md` P3.4 ("a safety policy:
two approvals on thresholds") and `docs/plans/evaluation.md` ("thresholds.yaml: change =
two approvals", and baseline updates deliberate/reviewed). The extraction gating tiers
also need the shared decision entry requested in that plan. Evaluation did not edit
`docs/DECISIONS.md` because it is shared.

## Decisions for the reviewers

1. Confirm the plan's numerical targets: false flags <= 2%, breach recall >= 90%,
   clean/scan rent + bond + agreement accuracy >= 95%, confident errors <= 1%,
   abstention <= 20%, rule versions 100%, zero missing cassettes.
2. Confirm **inclusive min/max**, following the YAML example. The prose uses < and >;
   a strict inequality would be a different approved policy and needs explicit handling.
3. Confirm `all_tiers` means **pooled plus each tier**, with unmeasured required tiers
   failing. Clean-only data cannot satisfy an extraction policy requiring scan. P4's
   remaining tiers must be ready before activation, or reviewers must explicitly choose
   and document a staged policy. Do not silently skip empty tiers.
4. Confirm the false-flag regression limit is **0.5 percentage points**, on the same
   baseline context, in addition to the absolute limit. 2.0% -> 2.5% is +0.5 pp,
   not +0.5% relative. A worse absolute score still fails the absolute threshold.

## Baseline is an external dependency, not fabricated data

P3.3 uses a declared stub extractor until P5.2 recordings exist. Such runs cannot pass
the quality checker or be saved by the baseline-candidate command. The first baseline
needs genuine clean-tier VLM recordings, complete replay evidence, and the reviewed
master commit SHA. P4 tiers must also satisfy the agreed policy's measurement scope.

The candidate records exact counts plus manifest/model/prompt/subset/case/gate context,
source commit and originating report hash. Reviewers must verify that commit is the
actual evaluated master revision; the code validates format, not Git ancestry. Candidate
files cannot overwrite the active baseline. Promotion is a separate human review step.
Pack/engine changes remain comparable; changing input/model/confirmation context does not.

## Validation scope

Negative-control tests copy the pack into a temporary directory and drive the real engine
through the case runner on all 60 CI records with a declared controlled truth sensor and
golden fixture PDF substitution. A negative bond tolerance fails false-flag checks;
moving notice-period v2's start one year later fails rule-version checks. Healthy numeric
controls pass those checks. These are rule-regression tests, not model performance or a
successful end-to-end release gate; the release checks reject their simulated components.

No teammate's rule/corpus code, actual policy, real model recording or CI configuration
was changed. The known Windows Alembic issue, missing DB service, classifier clause
alignment issue and independent tolerance/COVID oracle requests remain separately tracked.
