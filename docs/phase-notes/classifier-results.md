# Clause classifier results — keywords vs zero-shot NLI vs hybrid (2026-10-08)

## Data

`latch/classifier/data/public/test-clauses.jsonl`: 70 real clauses from public NSW and Victorian
leases, agency additional terms and NZ regulator examples (source URL per row in `notes`).

**Caveat: the labels were made by Claude (AI), not by a person,** and Claude also wrote the
keyword patterns and NLI statements. These numbers probably favour the classifiers. A team
member checking the labels and setting `human_verified: true` removes this caveat; then re-run
the commands below without `--include-ai-labels`.

Split (`compare_zero_shot.split`): fixed, stratified by (category, risk), by sha256 of the id.
- **dev**, 38 rows (14 review): patterns, statements, threshold and the hybrid rule were tuned here.
- **test**, 32 rows (11 review): scored once, after tuning was frozen.

Known leaks, for honesty: Claude collected all 70 texts, and one all-70 run was looked at before
the split was made (only its aggregate table, no per-row errors from the test half).

## Results on the held-out test half (32 clauses)

| classifier | category accuracy | macro-F1 (95% CI) | review recall | false-flag rate | review precision | s/clause |
|---|---|---|---|---|---|---|
| keywords v1 (before tuning) | 22/32 | 0.71 (0.45-0.85) | 9% | 0% | 100% | 0.000 |
| nli v1 (before tuning) | 14/32 | 0.47 (0.26-0.56) | 36% | 14% | 57% | 0.86 |
| hybrid v1 (before tuning) | 14/32 | 0.47 (0.26-0.56) | 36% | 14% | 57% | 0.87 |
| **keywords v2** | 24/32 | 0.79 (0.53-0.90) | 36% | **0%** | 100% | 0.000 |
| **nli v2** | 16/32 | 0.49 (0.25-0.60) | 27% | 10% | 60% | 1.03 |
| **hybrid v2** | 22/32 | 0.73 (0.48-0.86) | 45% | 10% | 71% | 1.03 |
| **embed** (MiniLM + LR, 237 training rows, 2% budget) | 24/32 | 0.76 (0.51-0.87) | 0% | 0% | n/a | 0.009 |
| **llm** (gpt-5.4-2026-03-05, prompt classify_v1, not tuned) | **31/32** | **0.97** (0.77-1.00) | **100%** | 14% | 79% | 0.17 |

False-flag rate = share of `ok` clauses wrongly marked `review` (plan target: at most 2%).
s/clause = laptop CPU. 95% intervals are bootstrap; with 32 rows they are wide.

## Reading it

- **Keywords v2 is the best free, offline option:** best category accuracy of the local models,
  no false flags, instant. Tuning on dev quadrupled its review recall on unseen clauses
  (9% -> 36%), but it still misses about two thirds of risky clauses. It is also the llm
  classifier's fallback when the API fails.
- **Zero-shot NLI did not work well on real lease language.** Topic accuracy stays about 50%,
  and it wrongly flags 10% of ordinary clauses, five times the 2% budget.
- **Hybrid catches the most risky clauses of the local models (45%)** but inherits NLI's 10%
  false flags.
- **The LLM classifier is far ahead:** 31/32 topics and every risky clause (11/11), at the cost
  of 3 extra flags on 21 ordinary clauses (a dishonour fee, pool chemicals at the tenant's cost,
  garden upkeep: arguable calls rather than clear mistakes). Its prompt was written once and not
  tuned on either half. On dev it scored 36/38, 100% recall, 8% false flags.
  **Extra caveat:** the labels are Claude's and this classifier is GPT; two large models may
  agree with each other more than with a person. Human-checked labels matter most for this row.
- **Embed (sentence embeddings + logistic regression) ranks risk best of the local models but
  its threshold was too strict.** Trained on 199 real student-accommodation and QLD clauses
  (labels drafted by the llm classifier, `train-clauses.jsonl`) plus the dev half. The plan's
  rule (lowest threshold with <= 2% false flags, on 5-fold out-of-fold scores) set the
  threshold to 0.76, and no test clause reached it, so it flagged nothing. That rule was fixed
  before the test run and is reported as-is. Threshold-free ranking quality (average
  precision / AUPRC on the test half; random = 0.34): **embed 0.81**, nli 0.60, keywords 0.58.
  So the model separates risky from ordinary clauses well; the budget needs choosing again
  (e.g. 5-10%) **before** the next test, ideally on human-checked labels.
- Cost: the two scoring runs used 4,008 input + 1,119 output tokens (about 2.5 US cents at
  third-party list prices of $2.50 / $15 per million). Per lease (~30 clauses) about 1-2 cents.
  Answers are cassetted in `latch/classifier/data/llm_cassettes/`, so re-runs are free.
- Training labels for embed came from the llm classifier (author `llm-draft`, 9,413 + 3,095
  tokens, about 7 US cents), so embed partly learns GPT's judgement. Human-checked training
  labels would make this a cleaner experiment.

## Reproduce

```
python -m latch.classifier.compare_zero_shot latch/classifier/data/public/test-clauses.jsonl --include-ai-labels --split dev
python -m latch.classifier.compare_zero_shot latch/classifier/data/public/test-clauses.jsonl --include-ai-labels --split test
# add --with-llm for the llm row (replays the saved answers; no API call)
# add --with-embed latch/classifier/data/public/train-clauses.jsonl for the embed row
```

The v1 rows come from the `classifier/keyword-tagger` patterns and nli_statements v1 at
threshold 0.8, scored on the same test half.

## Fine-tuned encoder (method fixed before training, 2026-10-08)

Written down before the first training run, so the test numbers cannot shape these choices:

- Model: the plan's `ClauseModel` (`latch/classifier/finetune.py`): all-MiniLM-L6-v2, every
  encoder weight trained, mean pooling, category head (7) + risk head (1); loss = weighted
  cross-entropy + weighted BCE.
- Data: train on `train-clauses.jsonl` (199 rows, llm-drafted labels); validate on the dev half
  of `test-clauses.jsonl` (38 rows); report the test half (32 rows) once.
- Hyper-parameters as the plan states for MiniLM: lr 5e-5, batch 16, up to 8 epochs, 10% warmup,
  weight decay 0.01, max length 128, early stop on validation macro-F1 (patience 2).
- Review threshold: lowest threshold with at most **5%** false flags on validation (2% means
  zero false flags with 24 ordinary validation clauses, which proved too strict for embed).
- Seeds 13, 42 and 1337; the table reports each seed and the mean.

### Results on the test half (scored once)

| seed | best epoch | val macro-F1 | category accuracy | macro-F1 (95% CI) | review recall | false-flag rate | AUPRC |
|---|---|---|---|---|---|---|---|
| 13 | 7 | 0.67 | 21/32 | 0.55 (0.34-0.63) | 0% | 0% | 0.66 |
| 42 | 1 | 0.35 | 10/32 | 0.38 (0.19-0.45) | 18% | 5% | 0.47 |
| 1337 | 3 | 0.52 | 20/32 | 0.55 (0.35-0.63) | 0% | 0% | 0.58 |
| **mean ± sd** | | | 17/32 | **0.49 ± 0.10** | 6% | 2% | **0.57 ± 0.09** |

Each seed trained in 25-76 s on a laptop CPU (8 threads); about 7 ms per clause to classify.

**Fine-tuning did worse than freezing the encoder** (embed: 24/32, macro-F1 0.76, AUPRC 0.81)
and was unstable across seeds (seed 42 stopped after epoch 1). Likely reasons, all expected at
this data size:
- 199 training rows are far too few to update 22 million weights reliably; the frozen encoder
  plus a small linear model has much less to over-fit.
- The training rows are skewed (139 of 199 `other`) and come mostly from student-accommodation
  rules, while the test clauses come from ordinary NSW/VIC leases (a domain shift).
- The training labels are GPT drafts, so they carry its noise.
- 38 validation rows give a noisy early-stopping signal.

This is a legitimate result for the report: with a few hundred labelled clauses, a frozen
pretrained encoder + linear classifier beats end-to-end fine-tuning, and a large model used
zero-shot (llm) beats both. More (human-labelled, in-domain) training data is what would
change it. The bundles are not committed (about 90 MB each); `train_finetune` recreates them.

## 2026-10-17 — llm mode with an open model (IMPLEMENTATION_PHASES P5.3)

Same test half (32 clauses, AI labels), same prompt (`classify_v1`, untouched), the open model the
Colab guide recommends, run on a local Ollama instead of Colab (CPU, nothing leaves the machine):

```
LATCH_CLASSIFIER__LLM_MODEL=qwen2.5-7b-latch LATCH_CLASSIFIER__LLM_BASE_URL=http://127.0.0.1:11434/v1 \
LATCH_CLASSIFIER__LLM_API_KEY=unused LATCH_CLASSIFIER__LLM_TIMEOUT_S=3000 \
python -m latch.classifier.compare_zero_shot latch/classifier/data/public/test-clauses.jsonl \
  --include-ai-labels --split test --with-llm
```

| classifier | category accuracy | macro-F1 (95% CI) | review recall | false-flag rate | review precision | s/clause |
|---|---|---|---|---|---|---|
| llm, gpt-5.4-2026-03-05 (2026-10-08, above) | 31/32 | 0.97 (0.77-1.00) | 100% | 14% | 79% | 0.17 |
| **llm, qwen2.5:7b (Q4, Ollama, 8k ctx)** | 26/32 | 0.81 (0.56-0.94) | 82% | 24% | 64% | 13.2 (laptop CPU) |
| keywords v2 (same run) | 24/32 | 0.79 (0.53-0.90) | 36% | 0% | 100% | 0.001 |

- One call for all 32 clauses (1,912 in / 799 out tokens), a real answer, not the keyword
  fallback (`llm usage: calls 1`). Cassette: `latch/classifier/data/llm_cassettes/` (model id
  `llm-qwen2.5-7b-latch@classify_v1`), so the row replays offline.
- The open 7B model is the second-best topic tagger here and catches 9 of 11 risky clauses, but
  flags 5 of 21 ordinary ones (24%, twelve times the 2% budget). It is a usable free fallback for
  the categories, not for the review flag; GPT stays the recommended `llm` model and keywords the
  production default until human-checked labels exist (P6.3).
- New setting `LATCH_CLASSIFIER__LLM_TIMEOUT_S` (default 60 s, unchanged behaviour) — a CPU model
  needs minutes for one lease.
