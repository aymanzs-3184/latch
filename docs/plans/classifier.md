# classifier.md — `latch/classifier/`

**The deep-learning deliverable.** Tags each clause with a category and a risk level
(`ok` / `review`). A TF-IDF + logistic regression baseline and a fine-tuned small
encoder are trained and evaluated on the same hand-written held-out set. The
classifier never produces a verdict: `review` becomes a "worth asking about" flag via
`latch/rules/review.py`, and the contract forbids anything stronger.

Suggested bundle: C. Phase 1.

## Boundaries

- **You own:** `latch/classifier/**`, `latch/db/models/clauses.py`,
  `latch/db/migrations/versions/clauses/`, `latch/config/classifier.py`, `mk/classifier.mk`.
- **You read:** `latch.contracts`, `latch.config`, `latch.legal.eras` (augmentation),
  `latch.db.session`; `corpus/clause_bank/` output (read-only, for synthetic training data).
- **Ports you implement:** `ClauseClassifier` (`build_classifier`), `ClauseStore`
  (`build_clause_store`).
- **Consumers:** `jobs` (classify + store), `api` (load clauses for reports),
  `evaluation` (runs your metrics module on the held-out set).

## Files

```
latch/classifier/
  __init__.py          build_classifier(s), build_clause_store(sm)
  _stub.py
  labels.yaml          categories + risk definitions + positive/negative examples
  ANNOTATION.md        labelling guide (how to decide "review"; tie-break rules)
  data/
    handwritten/*.jsonl   committed: hand-written clauses (the only test/val source)
    organic/              gitignored: real clauses with consent
  dataset.py           load → normalise → dedupe → split → augment
  baseline.py          TF-IDF + LR (category, risk)
  model.py             encoder + two heads (torch; train-time only)
  train.py             `python -m latch.classifier.train --model deberta-v3-small --seed 13`
  export.py            torch → ONNX + tokenizer.json + metadata.json; parity check
  predict.py           OnnxClassifier / BaselineClassifier (implements ClauseClassifier)
  threshold.py         choose review threshold for a false-flag budget
  metrics.py           macro-F1, per-label PRF, false-flag rate, bootstrap CIs, paired test
  compare.py           baseline vs encoder report (markdown)
  store.py             SqlClauseStore
  tests/
```

Heavy deps (`torch`, `transformers`, `scikit-learn`) are in the `classifier-train`
group. Runtime (`predict.py` ONNX path) needs only `onnxruntime`, `tokenizers`, `numpy`.
Import torch/sklearn **inside** the train/baseline modules, never at package import.

## Labels (`labels.yaml`)

```yaml
version: 1
categories:
  bond:          "Amount, payment, lodgement, or deductions from the bond."
  rent_increase: "When/how rent can go up; notice of increase."
  repairs:       "Who fixes what; urgent/non-urgent repairs; costs."
  entry:         "Rental provider/agent entering the premises; notice; inspections."
  fees:          "Any charge other than rent and bond (cleaning, keys, admin, pets…)."
  break_lease:   "Ending early; reletting costs; lease-break fees."
  other:         "Anything else (utilities, pets, gardens, parking, general)."
risk:
  ok:     "Nothing unusual for a renter to ask about."
  review: "A reasonable renter should ask about this before signing (e.g. an extra fee,
           entry without stated notice, blanket deductions, professional-cleaning
           requirements). Not a statement that the clause is unlawful."
```

Risk is a **question-worthiness** label, not a legality label. Put that sentence at the
top of `ANNOTATION.md`, because it is what keeps the classifier on the sensor side of
the architecture rule.

## Data (`dataset.py`)

Record (all sources, JSONL):
```json
{"id": "hw-0042", "text": "The renter must pay $150 for professional carpet cleaning at the end of the tenancy.",
 "category": "fees", "risk": "review", "era": "from_2021_03_29",
 "source": "handwritten", "author": "initials", "notes": ""}
```

Pipeline:
1. **Normalise**: NFKC, collapse whitespace; keep case (the encoder is cased).
2. **Dedupe**: exact on normalised text; near-dup = char 5-gram Jaccard ≥ 0.8 (MinHash is
   overkill below 10k rows — do pairwise with shingle sets).
3. **Split** — the rule from the architecture doc, made mechanical:
   - `test` and `val` come **only** from `handwritten` + `organic`.
   - `synthetic` (from `corpus/clause_bank`) goes to `train` only.
   - Handwritten split 50/25/25 train/val/test, stratified by `(category, risk)`, assigned by
     `int(sha256(id), 16) % 100` so it is stable as data grows.
   - Remove from `train` anything near-duplicate of a `val`/`test` item.
   - `test_no_leakage.py` asserts all three properties.
4. **Augment (train only)**: era swap via `eras.to_era(text, other_era)`; placeholder
   injection (replace a name-like span with `[PERSON_1]`) at p=0.2, because inference
   text is redacted.

Targets: ≥ 40 handwritten clauses per category, ≥ 25% of them `review`, both eras
represented. Label ~20% twice (two people) and report Cohen's κ — a model can't be
expected to beat human agreement, and the deck can say so.

## Baseline (`baseline.py`)

```python
def make_baseline(C: float) -> Pipeline:
    return Pipeline(
        [
            (
                "tfidf",
                TfidfVectorizer(
                    ngram_range=(1, 2),
                    sublinear_tf=True,
                    min_df=2,
                    lowercase=True,
                    strip_accents="unicode",
                ),
            ),
            ("lr", LogisticRegression(C=C, class_weight="balanced", max_iter=2000)),
        ]
    )
```

Two pipelines (category multiclass, risk binary). `C ∈ {0.1, 0.3, 1, 3, 10}` chosen on
`val` macro-F1 (category) / AUPRC (risk). Saved with `joblib`; artefact sha recorded.

## Encoder (`model.py`, `train.py`)

```python
class ClauseModel(nn.Module):
    def __init__(self, backbone: str, n_categories: int = 7) -> None:
        super().__init__()
        self.enc = AutoModel.from_pretrained(backbone)
        h = self.enc.config.hidden_size
        self.drop = nn.Dropout(0.1)
        self.cat = nn.Linear(h, n_categories)
        self.risk = nn.Linear(h, 1)

    def forward(self, input_ids, attention_mask):
        out = self.enc(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state
        pooled = (out * attention_mask[..., None]).sum(1) / attention_mask.sum(1, keepdim=True)
        z = self.drop(pooled)
        return self.cat(z), self.risk(z).squeeze(-1)
```

- Loss: `CE(cat, weight=inverse_freq) + λ·BCEWithLogits(risk, pos_weight)`, λ = 1.0.
- Backbones: `microsoft/deberta-v3-small` (needs `sentencepiece` for the tokenizer
  conversion — save the fast `tokenizer.json` at train time) and a MiniLM
  (`sentence-transformers/all-MiniLM-L6-v2` or `microsoft/MiniLM-L12-H384-uncased`).
- Hyper-params: lr 3e-5 (DeBERTa) / 5e-5 (MiniLM), batch 16, max_len 256, 8 epochs,
  linear warmup 10%, weight decay 0.01, early stop on val macro-F1 (patience 2).
- Reproducibility: `transformers.set_seed(seed)`, `torch.use_deterministic_algorithms(True,
  warn_only=True)`, `CUBLAS_WORKSPACE_CONFIG=:4096:8`; **three seeds** (13, 42, 1337),
  report mean ± std. CPU-trainable on a laptop in minutes at this data size; MPS/CUDA optional.
- Everything a run needs is logged to `runs/<timestamp>/` (gitignored): config, data
  hash, git sha, metrics, confusion matrix.

## Export and inference (`export.py`, `predict.py`)

- `torch.onnx.export(model, (ids, mask), "model.onnx", opset_version=17,
  input_names=["input_ids","attention_mask"], output_names=["category_logits","risk_logit"],
  dynamic_axes={"input_ids": {0: "b", 1: "t"}, "attention_mask": {0: "b", 1: "t"}, …})`.
- Parity check on `val`: max |Δlogit| < 1e-3 between torch and ONNX, and identical argmax.
  Optional dynamic int8 quantisation — only if Δ macro-F1 on val ≤ 0.5 pt.
- Artefact bundle: `model.onnx`, `tokenizer.json`, `labels.json`, `metadata.json`
  (`backbone`, `seed`, `data_sha`, `git_sha`, `threshold`, val/test metrics). Upload to
  the object store (or a GitHub release); pin `artefact_uri` + `artefact_sha256` in
  `ClassifierSettings`. `predict.py` verifies the sha before loading — a mismatched
  model refuses to start.

```python
class OnnxClassifier:                         # implements ClauseClassifier
    IS_STUB: ClassVar[bool] = False
    def __init__(self, bundle_dir: Path, threshold: float) -> None:
        self.sess = ort.InferenceSession(str(bundle_dir / "model.onnx"),
                                         providers=["CPUExecutionProvider"])
        self.tok = Tokenizer.from_file(str(bundle_dir / "tokenizer.json"))
        self.tok.enable_truncation(256); self.tok.enable_padding()
        meta = json.loads((bundle_dir / "metadata.json").read_text())
        self.model_id = f"{meta['backbone'].split('/')[-1]}@{meta['sha'][:12]}"
        ...
    def classify(self, clauses: Sequence[Clause]) -> list[ClauseLabel]:
        # batches of 16; softmax(category_logits); sigmoid(risk_logit);
        # risk = REVIEW if p >= threshold else OK
```

Deterministic at fixed weights: set `sess_options.intra_op_num_threads = 1` in tests to
make bit-identical outputs checkable.

## Threshold (`threshold.py`)

Pick the **lowest** `τ` on `val` such that false-flag rate (P(review | gold ok)) ≤ 2%;
among those maximise review recall. Store in `metadata.json`; `review_threshold` in
settings defaults to it. Report the resulting recall honestly — at a 2% false-flag
budget, recall may be modest; that is the trade the architecture chose.

## Metrics (`metrics.py`) — shared with evaluation

```python
def category_report(y_true, y_pred) -> dict      # per-label P/R/F1, macro-F1, confusion
def risk_report(y_true, p_review, tau) -> dict   # precision, recall, AUPRC, false_flag_rate
def bootstrap_ci(metric_fn, y_true, y_pred, n=1000, seed=0) -> tuple[float, float]
def paired_bootstrap_delta(metric_fn, y_true, pred_a, pred_b, n=2000) -> tuple[float, float, float]
    # (mean delta, 95% CI low, high) — "beats baseline" means CI low > 0
```

`compare.py` writes the side-by-side table (baseline, MiniLM, DeBERTa × 3 seeds) with
CIs to `docs/phase-notes/classifier.md`. The evaluation folder imports `metrics.py`
(read-only) so both folders report identical numbers.

## Store (`store.py`)

`SqlClauseStore.save`: upsert clauses (`ON CONFLICT (document_id, clause_id) DO UPDATE`)
and labels (`… (document_id, clause_id, model_id) DO UPDATE`) in one transaction.
`load(document_id)` returns clauses ordered by `ordinal` and the labels of the **most
recent** model id.

## Factory

```python
def build_classifier(s: Settings) -> ClauseClassifier:
    match s.classifier.mode:
        case "stub":
            return StubClassifier()
        case "baseline":
            return BaselineClassifier.load(s.classifier.artefact_uri)  # eval only
        case "onnx":
            return OnnxClassifier(fetch_bundle(s.classifier), s.classifier.review_threshold)
```

## Tests

- `test_labels_yaml.py`: categories match `contracts.ClauseCategory` exactly.
- `test_dataset.py`: split stability, no leakage, synthetic never in val/test, augmentation
  only in train.
- `test_metrics.py`: hand-computed tiny cases; bootstrap reproducible with a seed.
- `test_threshold.py`: synthetic scores → expected τ.
- `test_predict_onnx.py`: tiny randomly-initialised model exported in-test → runs, shapes
  right, deterministic, `ClauseLabel`s validate.
- `test_store.py` (`db`).
- `test_stub_contract.py` kept passing for the real classes.

## Tasks

- **C1** `labels.yaml`, `ANNOTATION.md`; start writing `handwritten/*.jsonl` (ongoing, all week 1).
- **C2** `dataset.py` + leakage tests.
- **C3** `metrics.py` + `threshold.py` + tests.
- **C4** `baseline.py` + a baseline row in the comparison report.
- **C5** `model.py` + `train.py` (MiniLM first — faster loop — then DeBERTa).
- **C6** `export.py` + parity check; `predict.py` + tests.
- **C7** `compare.py` → report with CIs and a paired bootstrap vs baseline.
- **C8** `store.py` + migration (`make migration SCOPE=clauses …`); factories.

## Done when

`make test-classifier` green; the comparison report exists with CIs; the pinned ONNX
bundle runs in `jobs` under 2 s for 40 clauses on a Fly shared-CPU machine; false-flag
rate on the held-out set is reported next to recall.
