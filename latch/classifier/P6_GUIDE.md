# Escano's P6: requirements, implementation and remaining work

P6 prepares the lease clause classifier for production. It identifies the topic of each
clause and whether a renter should ask about it (`ok` or `review`). It does not determine
legality.

Requirements: `docs/plans/IMPLEMENTATION_PHASES.md`, `docs/plans/classifier.md` and
`latch/classifier/ANNOTATION.md`.

## Implemented

- **P6.2:** ONNX export, verified bundles and inference for the embed classifier, without
  importing training libraries in the production inference path. Tiny-model tests cover
  mechanics; a separate pinned MiniLM run now provides real local export/calibration
  evidence and a frozen 32-row benchmark. See `results/P6_LOCAL_EVALUATION_2026-10-18.md`.
- **P6.1 tooling:** a blind annotation helper with explicit human confirmation,
  checkpoint/resume and independent second annotations. It does not generate human labels.
- **P6.3 preparation:** Escano selected LLM with keyword fallback. The decision and
  configuration steps are documented in `PRODUCTION.md`. Malformed-response fallback was
  hardened. A separate development-only threshold calibration tool rejects pending labels
  and known training overlap, without scoring the held-out test half.

Latest related regression run: **178 passed, 2 deselected**. Classifier type checks,
repository-source formatting/lint and import-boundary checks passed. The broader run still
has three untouched Alembic configuration tests failing on Windows locale decoding.
Full project and database end-to-end checks remain pending because make, Docker and the
test PostgreSQL service were unavailable.

## Human work and integration still required

- The **70 public clause records** now carry Fubin's confirmed labels and
  `human_verified: true` (2026-10-18). This records the user's confirmation, not an
  independent second annotation. Freeze this snapshot before further model evaluation.
- Write the **280 original human clauses**: currently **0/280 slots filled**.
- Obtain independent second annotations. ANNOTATION.md specifies at least 20% (56/280),
  while the P6.1 summary can be read as all 280; confirm the expected scope with Ayman.
- Local ONNX calibration and test scoring have been executed. At threshold
  `0.6108586486361781`, the learned detector missed all 14 reference-review test clauses.
  It must not be promoted on the basis of zero false flags. Stronger confirmation needs
  better training labels and a separately collected, independently labelled test set.
- Configure and evaluate the team's actual LLM endpoint/model. This local embed benchmark
  does not evaluate the selected LLM production route.
- Run full checks in the team's environment and compare against current remote master,
  including Tom's possible parallel work, before committing.

The plan explicitly states: "Claude can build a small labelling helper ... but must not
fill in labels." AI-written text must remain synthetic after review.

## Start with ten human annotations

From the project root, using Python with the project dependencies installed:

```powershell
python -m latch.classifier.annotate --input latch/classifier/data/public/test-clauses.jsonl --out .cache/p6/public-checked.jsonl --author Fubin --limit 10
```

Categories: `bond`, `rent_increase`, `repairs`, `entry`, `fees`, `break_lease`, `other`.
Risk: `review` means worth asking about before signing, not unlawful; otherwise use `ok`.
Type `yes` to record your own answers, `s` to skip or `q` to stop. Repeat the same command
to resume. Do not inspect model predictions before giving your labels.

The current public rows are already marked verified, so this first-review command will
skip them. It remains available for future unverified rows; use the independent
second-annotation workflow in PRODUCTION.md when appropriate.

Alternatively, annotations can be collected in chat in batches of five to ten clauses.
The person supplies independent labels; the assistant records only their explicit answers.

## Files and submission

The actual project root is the second `DTE203-master` directory inside the desktop folder.
The downloaded ZIP has no Git history and cannot establish that remote master is current.
The change archive contains only this task's code, tests and documentation, excluding
dependencies, caches, credentials, weights and real leases.

Detailed English handover: `PRODUCTION.md` and the 2026-10-18 entry in
`docs/phase-notes/classifier.md`. No push, merge or deployment was performed.
