# ARCHITECTURE.md — how a lease becomes a report

One picture of the whole system. Detail for each box lives in `docs/plans/<folder>.md`;
the exact stage machine is in `docs/plans/jobs.md`.

```
  Student's phone (web/, Next.js)
        │  photo or PDF
        ▼
 ┌──────────────┐   presigned PUT   ┌──────────────────┐
 │  latch/api   │ ────────────────> │  object store    │  raw/<case>/<doc>  (expires)
 │  FastAPI     │                   │  (MinIO / S3)    │
 └──────┬───────┘                   └────────┬─────────┘
        │ enqueue job (Postgres)             │
        ▼                                    ▼
 ┌─────────────────────── latch/jobs  (worker, one stage at a time) ───────────────────────┐
 │                                                                                         │
 │  1. RENDER + REDACT   latch/extraction (text_layer, render) + latch/privacy (redact,    │
 │         │             paint)                                                            │
 │         ▼                                                                               │
 │  2. EXTRACT           latch/extraction  ── model reads the redacted pages ──> values    │
 │         │                                                     + confidence per field    │
 │         ▼                                                                               │
 │  3. GATE              latch/jobs/logic ── any field < 0.85? ──> ask the student ─┐      │
 │         │                                                                        │      │
 │         │ <───────────────────────────────── answers (source="user") ────────────┘      │
 │         ▼                                                                               │
 │  4. CLASSIFY          latch/extraction/segment + latch/classifier ──> clause tags       │
 │         │                                                                               │
 │         ▼                                                                               │
 │  5. RULES             latch/rules/engine  <── rule pack (YAML) <── rulegen/ <── Act     │
 │         │             (the ONLY place legality is decided)          latch/legal/        │
 │         ▼                                                                               │
 │  6. REPORT            latch/report ── message keys ──> plain-English report             │
 │                                                                                         │
 └──────────────────────────────────────────┬──────────────────────────────────────────────┘
                                            ▼
                                  Report shown on the phone
                                  (later: latch/privacy/purge deletes the documents)

 Every arrow between folders goes through a type in latch/contracts/.
 latch/evaluation/ + corpus/ replay the same stages offline to score each model.
```

## How each step works

**Upload (`latch/api`, `web/`).** The browser asks the API for a presigned URL and uploads
the file straight to the object store, so the API never handles the file bytes. Starting a
check puts a job on a Postgres-backed queue that `latch/jobs` works through.

**1. Render + redact (`latch/extraction`, `latch/privacy`).** Each page is turned into text
(the PDF text layer, or OCR for photos) and an image. Names, phone numbers, emails and
similar details are swapped for placeholders and painted over on the image. The unredacted
text only ever exists in memory; only the redacted version is saved.

**2. Extract (`latch/extraction`).** A vision/language model reads the redacted pages and
reports the values exactly as printed (rent amount, rent period, bond, dates), each with a
confidence score. It does no maths and makes no legal call.

**3. Gate (`latch/jobs/logic.py`).** Any value under the 0.85 confidence threshold, or a
required value that is missing, is sent back to the student to confirm or type in. The job
pauses until they answer, and nothing uncertain reaches the rules.

**4. Classify (`latch/extraction/segment.py`, `latch/classifier`).** The lease is split
into clauses and each clause is tagged with a category and a risk level. A tag can only
ever say "worth a look" (`review`), never "this is illegal".

**5. Rules (`latch/rules`).** Pure code with no network or database access. It converts
values deterministically (e.g. monthly rent to weekly in `derive.py`), picks the rule
version in force on the lease's dates, and decides each outcome. The rule pack is
generated from the *Residential Tenancies Act 1997* (Vic) by `rulegen/`, using the legal
corpus held in `latch/legal`.

**6. Report (`latch/report`).** The engine's output is message keys plus parameters, with
no English in it. The report folder turns those keys into plain-English findings and next
steps from the locale files.

## Which parts are deep learning

Two parts use deep learning: **extraction** and the **clause classifier**. Everything that
decides an outcome is ordinary code.

| Component | Deep learning? | What it does | What it is not allowed to do |
|---|---|---|---|
| Extraction (`latch/extraction`) | **Yes.** A vision-language model (GPT via `vlm/openai_client.py`) | Reads the six lease values off the redacted page images and text, and runs several samples so agreement between them gives the confidence score | Do arithmetic, judge legality, or see unredacted text |
| Clause classifier (`latch/classifier`) | **Yes** in most modes; picked with `LATCH_CLASSIFIER__MODE` | Tags each clause with a topic (category) and `ok` / `review` | Say a clause is a breach: a classifier `Flag` with `BREACH` fails validation |
| OCR (`extraction/text_layer.py`) | Partly: Tesseract's built-in LSTM | Turns scans and photos into text | — |
| Redaction (`latch/privacy`) | No: patterns and name rules (spaCy NER is off by default) | Finds and masks personal details | — |
| Rules (`latch/rules`) | **No.** Deterministic Python + YAML rule pack | Converts values (e.g. monthly rent to weekly), picks the rule version in force on the lease's dates, and decides each outcome (`breach`, `compliant`, `insufficient_data`, ...) with the exact numbers used | Import a model, HTTP client or database driver (enforced by `.importlinter`) |
| Report (`latch/report`) | No: templates | Turns message keys into plain English | — |
| Retrieval (`latch/retrieval`) | Yes: MiniLM sentence embeddings + BM25 | Searches the Act's text | — (off by default, not in the MVP) |

**Classifier modes compared** (held-out test half, 32 real clauses;
`docs/phase-notes/classifier-results.md`). Labels were drafted by AI, so treat these as
indicative:

| Mode | How it works | Category accuracy | Catches risky clauses |
|---|---|---|---|
| `keywords` | Hand-written patterns, no ML (the fallback) | 24/32 | 36% |
| `nli` | Zero-shot DeBERTa NLI model | 16/32 | 27% |
| `embed` | Frozen MiniLM embeddings + logistic regression | 24/32 | 0% at the current threshold (ranks best of the local models, AUPRC 0.81) |
| `finetune` | MiniLM fine-tuned end to end (`finetune.py`) | 17/32 (mean of 3 seeds) | 6% |
| `llm` | Large language model, one call per lease | **31/32** | **100%** |

The short version: **the classifier says "this clause is worth a look"; the rules say "this
bond is over the legal maximum".** The deep-learning parts only produce inputs, and the rule engine is the
only thing that can produce a breach. That keeps every legal finding traceable to a section of
the Act and a calculation someone can check.

## The rule that holds it together

The models are sensors, not judges: they read values and tag clauses, and only
`latch/rules/engine.py` decides whether something breaches the Act (see `CLAUDE.md`).
Folders talk to each other only through the types in `latch/contracts/`, and
`latch/jobs/wiring.py` connects the real components (or stubs) together.
