# P6 local calibration and classifier benchmark — 2026-10-18

## Outcome

Real local training, ONNX export, development-only calibration and one frozen test run
were executed. **The learned review detector is not acceptable for production:** it
flagged none of the 14 reference-review clauses in the 32-row test set. Zero false flags
must not be described as success without reporting this zero recall.

The selected production mode remains **LLM with keyword fallback**. No live LLM service
was configured or evaluated, and no production settings were changed. This local benchmark
does not complete all of P6 or certify deployment readiness.

## Data, model and protocol

- Encoder: `sentence-transformers/all-MiniLM-L6-v2`, pinned revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`.
- Source: [sentence-transformers/all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41).
- Model: frozen sentence encoder plus two logistic-regression heads, training seed 13;
  no encoder fine-tuning or hyperparameter search in this run.
- Training: 199 retained public clauses; **all
  199 training labels remain unverified drafts**.
  No public calibration/test rows were included in fitting. No exact/near-duplicate
  overlap was detected under the project's character-shingle Jaccard >=0.8 rule.
- Evaluation reference: 70 Fubin-approved records, split into 38 development and 32 test
  rows with the existing category/risk-stratified procedure. This is user-approved
  reference data, not an independently blind-labelled gold standard. No second-annotator
  agreement is established; the 280 handwritten slots remain unfilled.
- Training label counts: `{'ok': 143, 'review': 56}`.
- Training category counts: `{'other': 139, 'repairs': 13, 'break_lease': 12, 'entry': 6, 'fees': 19, 'bond': 6, 'rent_increase': 4}`.
- Public label snapshot: `1e2aafc1938524ed879807e040e86696bd46beaa4e12a5138fd13ecd6b6c02bb`.
- Test inputs and model hashes were frozen before scoring; test rows were scored once
  for ONNX and once for the unchanged keyword baseline. No subsequent threshold or model
  tuning used these test results. Neither fitted heads nor the chosen threshold were
  selected to improve the final test score.

## Development calibration

Final ONNX threshold: **`0.6108586486361781`**.

The existing policy chooses the lowest threshold with an empirical false-flag rate <=2%
on development data. There are 20 reference-ok and 18
reference-review development clauses. One false flag would be 5%, so the 2% constraint
allows **zero** false flags at this sample size.

At the chosen threshold, development false-flag rate was 0.0%
and review recall was **0.0%**. This is a degenerate operating point:
the model marks nothing for review. The calibration procedure ran correctly, but it did
not find a useful review detector under the fixed policy and current data/model.

Calibration was performed on ONNX probabilities after export, then stored in the pinned
bundle. The original training OOF threshold was `0.6943661907078321`;
it is not the deployed threshold. `model.joblib` retains that training-time threshold.
The final ONNX metadata is authoritative for this benchmark.

## Frozen test results

| Measure | ONNX embed | Keywords (descriptive reference) |
|---|---|---|
| Rows | 32 | 32 |
| Category accuracy | 22/32 (68.8%) | 27/32 (84.4%) |
| Category macro-F1 | 0.700 | 0.813 |
| Macro-F1, row-bootstrap 95% CI | 0.441–0.836 | 0.563–0.951 |
| Review recall | 0.0% (0/14) | 35.7% (5/14) |
| Review recall, Wilson 95% CI | 0.0%–21.5% | 16.3%–61.2% |
| False-flag rate | 0.0% (0/18) | 0.0% (0/18) |
| False-flag rate, Wilson 95% CI | 0.0%–17.6% | 0.0%–17.6% |
| Review precision | 0.0% (no predicted reviews) | 100.0% |
| Review average precision (AUPRC) | 0.706 | 0.638 |
| Missed reference-review clauses | 14/14 | 9/14 |
| Inference time for 32 clauses | 0.284 s | 0.007 s |

Precision is represented as zero by the metric implementation when nothing is predicted
positive; it is not evidence of a measured population precision of zero. The observed
0/18 false flags has a 95% Wilson upper bound of about 17.6%, so it cannot establish a
population false-flag rate <=2%. Bootstrap intervals resample individual rows and do not
adjust for dependence among clauses from the same document/source.

Timings are local inference-only measurements on this machine, excluding model loading.
They are not Fly.io shared-CPU measurements, a production SLA, or a cold-start benchmark.

### Per-category F1

| Category | Test support | ONNX F1 | Keywords F1 |
|---|---|---|---|
| bond | 3 | 1.000 | 1.000 |
| rent_increase | 2 | 1.000 | 1.000 |
| repairs | 7 | 0.667 | 0.875 |
| entry | 3 | 0.500 | 0.750 |
| fees | 4 | 0.400 | 0.667 |
| break_lease | 3 | 0.667 | 0.500 |
| other | 10 | 0.667 | 0.900 |

The paired row-bootstrap ONNX-minus-keywords macro-F1 delta is -0.120, 95% CI
-0.306 to 0.065. This is descriptive only: the interval includes zero and
the historical baseline exposure described below prevents a clean independent comparison.

## Historical split limitation

The public split depends on category/risk groups. Revising labels can therefore move
IDs between development and test. Comparing the pre-Fubin snapshot with this frozen run
found **13 of the current 32 test IDs in the previous public development
half**, on which keyword patterns were previously tuned:

`pub-0013, pub-0016, pub-0017, pub-0020, pub-0033, pub-0038, pub-0040, pub-0045, pub-0049, pub-0053, pub-0055, pub-0056, pub-0058`

This run's embed training excludes all 70 public rows, but the keyword baseline is not
independent of all current test rows. These 70 public clauses also have a previous project
evaluation history. Do not present this as a pristine unseen benchmark or use it to claim
superiority over another model. Future confirmation needs a separately collected,
independently labelled test set and a split frozen before tuning; do not move IDs or
relabel difficult examples to improve a score.

## Export checks and artifact identity

- Validation texts: 38 development rows; no test rows for export parity.
- Maximum probability difference: `2.4170609647100605e-07`.
- Maximum LR-logit difference: `8.61732264878512e-07`.
- Both differences were below 0.001, with identical category/risk decisions at the
  export-time threshold `0.6943661907078321`. The final threshold was subsequently
  calibrated on the actual ONNX numerical path, not by repeatedly adjusting the test score.
- Final manifest SHA-256: `d76a6680e1ab3f9a7cf487b7de26ca05fb088775ecfd0460d1079c77479575f5`.
- Frozen experiment SHA-256: `c870106e6ca1092c2b25b47c19708e5a05c704e014b04652e2465a2f9bf1db67`.
- Complete counts, IDs, per-label metrics, predictions, package versions and source
  hashes are in `p6-local-2026-10-18.json` beside this report.

Model weights are kept under the ignored local `.cache/p6-evaluation-20261018/run-01/onnx`
directory and in a separate local model archive; do not commit weights or caches to Git.

## Reproduction

Install the existing locked classifier, classifier-train and retrieval groups. Obtain
the exact encoder revision above and record `repo_id`, `revision`, `snapshot_path` and
`model_card` in a local model-source JSON. With the same frozen label snapshots:

```text
python -m latch.classifier.local_benchmark prepare --training latch/classifier/data/public/train-clauses.jsonl --public latch/classifier/data/public/test-clauses.jsonl --encoder <local-pinned-encoder-directory> --model-source <model-source.json> --allow-draft-training --out .cache/p6-new-run
python -m latch.classifier.local_benchmark score-test --run .cache/p6-new-run
```

Use a new directory only for an explicitly recorded reproduction or a genuinely new
experiment, not to repeatedly optimise against this already-observed test set. The
workflow rejects modified frozen inputs and automatic repeated scoring in the same run.
Training with unverified drafts is opt-in and remains a report limitation.

## Remaining work

1. Keep the learned ONNX review detector out of production at this operating point.
   Do not silently relax the 2% false-flag policy to obtain a better recall figure.
2. Improve training coverage and label quality using development data and the required
   human-written/double-annotated data. The current training pool is dominated by `other`.
3. Pre-register any changed false-flag policy or model choice before obtaining new final
   test results. An independently labelled confirmation set is needed for stronger claims.
4. Evaluate the selected live LLM separately once the team's endpoint/model configuration
   is available, and count real LLM responses separately from keyword fallback responses.
5. Complete independent annotations, full integration checks and target-host latency checks.

Related code regression: **178 passed, 2 deselected**. Classifier lint, formatting,
type checks and all three import-boundary contracts passed. These code checks are
separate from model-quality results; passing them does not repair zero review recall.

No live API requests, production switch, remote push, merge or deployment were performed.
