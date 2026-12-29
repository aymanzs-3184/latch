# Comparing two leases

Upload an old and an updated lease at `/compare`. No account, history table, paid model API
or pgvector index is needed. The user chooses which file is old; similarity does not establish
chronology, common ownership or legal validity.

## Run with the existing app

The normal API now includes `POST /v1/comparisons`. Start the existing app normally after
installing the extraction and classifier dependency groups and preparing the public weights:

```sh
uv sync --locked --group extraction --group classifier
uv run --group extraction --group classifier python -m latch.comparison.prepare
```

No change to `.env`, the core lease-check contracts, the database or migrations is required.
The model directory is `.cache/comparison-minilm/` relative to the repository root; start the
API there. Weights and their tokenizer are ignored by Git. Preparation is explicit and
verifies a pinned revision and checksums; requests never download anything.

## Run comparison on its own (Windows / VS Code)

From `DTE203`, activate the existing virtual environment or use its Python explicitly.
Terminal 1:

```powershell
.\.venv\Scripts\python.exe -m latch.comparison
```

This starts a comparison-only API at `http://127.0.0.1:8765`. It needs neither PostgreSQL,
MinIO, a worker nor a model API key. Use `--port 8766` if the port is occupied.

Terminal 2, from `DTE203/web`:

```powershell
$env:COMPARISON_API_ORIGIN = 'http://127.0.0.1:8765'
pnpm install --frozen-lockfile
pnpm dev
```

Open `http://localhost:3000/compare`. Other website routes still use `API_ORIGIN` (normally
port 8000), so the normal stack must also run to perform a separate lease check. Stop the
servers with Ctrl+C. Remove `COMPARISON_API_ORIGIN` when using the integrated API:

```powershell
Remove-Item Env:COMPARISON_API_ORIGIN
```

Restart/rebuild Next.js after changing a proxy origin. The hosted mock preview intentionally
disables comparison rather than returning canned comparison results.

## What is compared

- Existing extraction's real text reader and improved segmenter handle PDF, .docx, JPEG and
  PNG (10 MiB and 20 pages each). Word conversion needs the existing Gotenberg service;
  photos/scans need the existing Tesseract installation and settings. An unreadable page is
  an error, rather than a silent omission. OCR pages carry an explicit recognition warning.
- Exact matches are paired first, keeping duplicates. Remaining candidate clauses are
  aligned one-to-one using local semantic cosine similarity plus lexical similarity.
  Ambiguous, split and merged clauses can appear as removal/addition; no forced match.
- The local model is the quantised ONNX export of MiniLM (384 dimensions), running on CPU.
  Only the first 256 tokens guide semantic matching; the **entire** segmented clause is
  compared and displayed. Scores and heuristic cutoffs are not calibrated probabilities.
- Token-level differences preserve amounts, dates, case, punctuation, “not”, “may” and
  “must”. Unicode presentation forms and whitespace are ignored for equality only.
  Moving an otherwise unchanged clause is shown separately from changing its wording.
- Full extracted text differences also expose cover text/headings omitted by the segmenter.
  This is a text comparison, not a comparison of visual page layout, handwriting or images.
- The text comparison labels no change safe, unlawful, fixed, or a legal improvement. The
  existing rule engine remains the only producer of legal breach determinations.

## Lease check of both versions (risk change)

With "Also check both versions" ticked (the default), `/compare` also runs the ordinary lease
check on each file: the same upload, redaction, extraction, review step, rules and report as
the home page, in one case (old first, so the second upload joins the first one's case
cookie). When both finish, `GET /v1/comparisons/risk?old=<determination_id>&new=<...>`
(`latch/api/routes/comparisons.py`, logic in `risk.py`) returns both full reports and how the
update moved each report item:

- **Rule items:** a breach counts as *removed* only if the same rule assessed the updated lease
  and found nothing (compliant / not applicable), and as *added* only if it assessed the old
  lease and found nothing. If either side lacks information or the rule is off, the item is
  *unclear* and credited to neither.
- **Flagged clauses** are followed through this package's own one-to-one clause alignment
  (local embeddings; lexical only if the model is not prepared). Removed or reworded-and-no-
  longer-flagged = *removed*; added or reworded-and-newly-flagged = *added*; same item at a
  different severity = *reduced* / *increased*. Unchanged wording is never credited to the
  update, even if the classifier flagged it in only one of the two checks.
- **Direction:** good change (`improved`), bad change (`worsened`), `mixed`, or no change.
  "Risk averted" counts removed items by their old severity. These labels describe Latch's
  own checks only; they never say the updated lease is lawful or safe to sign.

The checks are stored like any lease check (redacted pages, model processing disclosed, purge
policy) until "Delete both checks", "Clear files and results" or a new comparison removes them.
Two checks count twice towards the per-case hourly check limit. Live smoke with real services:
`node web/scripts/live-compare-smoke.mjs <old> <updated>` (from `web/`).

## Handling and limits

Lease bytes, text, vectors and results live in the request's memory, not in a database,
object store or server-side document cache. Only public model weights persist. The browser
holds selected files/results until clearing or leaving the page; nothing is written to
localStorage/sessionStorage. The route creates no case cookie and responses use `no-store`.
OCR/conversion tools may use temporary working files internally; the configured Word converter
processes .docx files, so its own temporary-storage policy still applies. This makes no claim
about provider/operating-system backups, process memory zeroisation or browser internals.

JSON contains two base64 files. A streamed body limit is enforced before parsing; per-file
limits are checked again after decoding. The service limits extracted text to 150,000 characters,
300 sections and 12,000 characters per section. One comparison per API process runs at once;
the rest receive an actionable retry response. The in-memory rate cap is 30 requests per hour
per direct peer IP (shared behind a proxy); multi-worker/distributed limits need deployment review.

## Validation

```sh
uv run --group extraction --group classifier pytest latch/comparison/tests -q
uv run --group extraction --group classifier ruff check latch/comparison latch/api/main.py
uv run --group extraction --group classifier mypy latch/comparison
```

The optional real-model test skips on machines without the pinned weights. It makes no network
calls. To run the real browser test, start the comparison API above, build the web app with
`COMPARISON_API_ORIGIN=http://127.0.0.1:8765`, then from `web` in PowerShell:

```powershell
$env:PLAYWRIGHT_CHANNEL = 'msedge'
$env:LATCH_COMPARE_LIVE = '1'
$env:LATCH_TEST_LIVE_BUILD = '1'
pnpm exec playwright test tests/browser/comparison.spec.ts
```

The test uploads generated synthetic PDFs through the real HTTP route/local model, checks
side-by-side amounts and cover text, identical documents, unsupported inputs, clearing,
storage, keyboard/accessibility and mobile/desktop layout. It never uploads a real lease.

Model source and instructions: [Xenova/MiniLM](https://huggingface.co/Xenova/all-MiniLM-L6-v2),
[original sentence-transformers model](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2).
Pinned revision: `751bff37182d3f1213fa05d7196b954e230abad9` (Apache 2.0).
