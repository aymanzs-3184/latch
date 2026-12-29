# P6 — classifier production handover (2026-10-18)

## Status and human decision

Escano explicitly selected **LLM with keyword fallback** in the Codex conversation on
2026-10-18. This is a mode selection, not evidence of model quality or deployment.
The factory default stays `stub` for development. No live classifier API calls were made
and no deployed settings were changed. A pinned public MiniLM encoder was subsequently
downloaded for local training/export and a benchmark; see the local results section below.

For the deployment environment, set `LATCH_CLASSIFIER__MODE=llm`. Set
`LATCH_CLASSIFIER__LLM_MODEL` to the team's actual pinned model ID and configure its
`LATCH_CLASSIFIER__LLM_BASE_URL` and `LATCH_CLASSIFIER__LLM_API_KEY` in the deployment's
secret store. The key and model otherwise fall back to extraction settings; the base URL
does not. Confirm the team's P5 endpoint and structured-output support. Do not commit keys.
An unset key can silently use keywords, so check stored label `model_id` values in a live
smoke run: `llm-...` means LLM, `keywords-...` means fallback. A non-stub wiring check alone
does not prove a live model was called. Existing LLM risk scores (0.9/0.1) are fixed tags,
not calibrated probabilities; the embed threshold must not be applied to them.

Fallback now also handles malformed/corrupt JSON, null label lists, duplicate IDs and
unknown IDs. It returns the entire lease's keyword labels rather than accepting an
ambiguous partial response. Tests use fake clients; the deployment owner still needs to
check a real endpoint with approved redacted sample data.

## P6.1 — people still needed

Public test file update (2026-10-18): **70 rows confirmed by Fubin**, with
`author: Fubin` and `human_verified: true`, following the user's explicit confirmation
and instruction to adopt that file. This does not establish independent blind annotation
or a second annotator's agreement. Clause text and public source references are retained.
The handwritten template remains **280 slots, 0 filled**.

For future unverified rows, the first-review helper can be used as follows:

```powershell
python -m latch.classifier.annotate --input latch/classifier/data/public/test-clauses.jsonl --out .cache/p6/public-checked.jsonl --author Fubin --limit 10
```

Repeat to resume, or use `--limit 70`. Text and provenance are preserved. Each saved answer
requires the person's category, risk and explicit `yes`; skip/quit leaves it unverified.
The source file is never overwritten. Once all answers are checked, have the owner copy
the completed file back into the public dataset through normal code review.
The current 70 verified rows are skipped by this helper. Use the canonical public file
as the input to subsequent preparation/calibration; do not assume this command creates
an output file when no pending rows exist.

The 280 original clauses must be written by people using `ANNOTATION.md`; the helper
intentionally skips blank slots. For a second annotator, use a separate output and
`--secondary --author <different initials>` against the first-reviewed file. Prior labels
are not shown. `ANNOTATION.md` specifies at least 20% independently labelled (56/280),
while the P6.1 summary can be read as all 280; confirm the required total with Ayman.
AI text remains synthetic even after review. Keep donated real material outside Git.

## P6.2 — implemented ONNX embed route

Implemented the plan's **embed** option: Optimum exports the transformer; masked mean
pooling and L2 normalisation plus the two LR heads run in NumPy. Inference imports only
the existing application dependencies plus `tokenizers`, `onnxruntime`, `numpy`, with no
torch, transformers, sentence-transformers, sklearn, optimum or onnx imports. A subprocess
test actively blocks those imports. Finetune export is outside this selected option.

Exporting requires the existing locked classifier-training and retrieval groups (the
latter supplies sentence-transformers). No shared dependency files were edited:

```text
uv sync --frozen --group classifier --group classifier-train --group retrieval
```

To keep public development rows available for calibration, use the new opt-in switch:

```text
python -m latch.classifier.train_embed --input <checked-training.jsonl> --no-public-dev --out .cache/p6/embed/model.joblib
python -m latch.classifier.export --artefact .cache/p6/embed/model.joblib --sha256 <joblib-sha> --validation <separate-validation.jsonl> --out .cache/p6/onnx
```

Use genuinely separate training and validation data; no test rows for training or export
parity. The exporter supports Transformer + mean Pooling + Normalize encoders only; it
rejects other pooling/projection/prompts instead of silently changing their meaning.
Parity checks require max absolute LR logit error and probability error < 1e-3, identical
category argmax and identical risk flags. The final output is published only after parity
passes. Check `metadata.json` for parity evidence and `bundle.sha256` for the deployment pin.

Bundle: `model.onnx`, `tokenizer.json`, `metadata.json`, `manifest.json`. The SHA setting
pins **manifest.json**, whose hashes cover all three runtime files including LR heads and
threshold. This differs from the older fine-tune setting that pins only model.pt.
Load verified bytes on CPU; no remote fetch or pickle loading in ONNX inference.
Model IDs include the manifest hash, missing categories receive score 0, empty input is
supported, batch size is 16, and token length is pinned in metadata.

Alternative ONNX deployment settings (not the production mode selected by Escano):

```text
LATCH_CLASSIFIER__MODE=onnx
LATCH_CLASSIFIER__ARTEFACT_URI=<absolute local bundle directory>
LATCH_CLASSIFIER__ARTEFACT_SHA256=<contents of bundle.sha256>
```

Real weights were absent from the original project ZIP and must not be committed. Initial
tests use a tiny random local BERT to verify mechanics. The later local benchmark trained
real LR heads on the pinned MiniLM encoder and exported a real ONNX bundle, kept in ignored
local storage. This does not establish Fly.io latency or suitability for deployment.

## P6.3 — mode chosen; local calibration executed; live verification pending

The production choice above is recorded here, pending entry into the shared decision log
by its owners. A local ONNX calibration and benchmark were subsequently executed; this is
separate from validating the chosen live LLM route.

For ONNX/embed comparison, a fully human-checked public set can calibrate the development
half at the existing 2% false-flag budget:

```text
python -m latch.classifier.calibrate --input latch/classifier/data/public/test-clauses.jsonl --bundle .cache/p6/onnx --sha256 <bundle-sha> --out .cache/p6/calibration.json
```

The command refuses AI/pending/synthetic labels, unknown training provenance and training
ID overlap; it records label hash, model IDs and held-out IDs and never classifies test.
Legacy joblib artefacts without training IDs require retraining before calibration.
ID checks do not replace the dataset's text/near-duplicate leakage audit: retain the
prepared split evidence too. The older default train_embed includes the public dev half,
so it is deliberately refused here unless rebuilt with independent training data.

After people freeze labels, mode and thresholds, run the final held-out comparison with
false-flag rate beside recall and confidence intervals. Do not use `--include-ai-labels`
to claim P6.1 is finished. Live LLM evaluation needs the team's endpoint/key; offline
keyword fallback results must be named as fallback, not as LLM results.

### Executed local experiment (2026-10-18)

`local_benchmark.py` separates preparation/calibration from one-time frozen test scoring.
Report: `results/P6_LOCAL_EVALUATION_2026-10-18.md`; complete evidence:
`results/p6-local-2026-10-18.json`.

- Training: 199 public clauses with unverified draft training labels; no public evaluation
  rows used for fitting, and no train/public exact or near duplicates found.
- Development/test: 38/32 Fubin-approved public clauses. Final ONNX threshold:
  **0.6108586486361781**, selected only on development under the unchanged 2% budget.
- Development: 0 false flags but **0 review recall**. Test: category accuracy 22/32,
  macro-F1 0.700, 0/18 false flags and **0/14 reviews detected**. This is not a usable learned
  review operating point; do not replace the selected production mode with this model.
- Keywords: category accuracy 27/32, macro-F1 0.813, 5/14 reviews detected, 0/18 false flags.
  This is descriptive: 13 current test IDs belonged to a historical public development
  split used for keyword tuning. The report documents this exposure and wide uncertainty.
- Model and threshold were not retuned after the test results. No live LLM evaluation,
  target-host benchmark, deployment or full P6 acceptance is claimed.

## Validation and remaining integration checks

See the appended entry in `docs/phase-notes/classifier.md` for executed checks. Full
`make check` / `make e2e-stub` is not claimed: this Windows environment has no make/docker
and no test PostgreSQL service. Run those in the team's normal environment before merge.
This project came from a ZIP with no Git history, so it cannot prove the latest remote
master or whether Tom has parallel changes. Compare the change set against current
master before committing. No remote push or merge was performed.

Implementation references: [Optimum export API](https://huggingface.co/docs/optimum-onnx/onnx/package_reference/export),
[ONNX Runtime Python API](https://onnxruntime.ai/docs/api/python/api_summary.html).
