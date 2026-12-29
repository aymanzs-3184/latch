# Running Latch locally

How to set up your model access (an API key, or your Claude login) and start the whole app:
database, API, worker and website.

## 1. Where the API key goes

All settings go in **`DTE203/.env`**, the file next to `pyproject.toml`. It is gitignored,
so never commit it and never paste a key anywhere else. If the file is missing, copy
`.env.example` to `.env` first.

### Current setup: GPT-5.4 through OpenRouter (both layers)

`.env` is already configured. **Paste your OpenRouter key in one place**, the
`LATCH_EXTRACTION__API_KEY=` line in the `# --- extraction ---` block:

```ini
LATCH_EXTRACTION__API_KEY=sk-or-v1-...          # <-- your OpenRouter key, nothing else to change
```

Both layers use that one key:

| Layer | Settings in `.env` | Key comes from |
|---|---|---|
| Extraction | `PROVIDER=openai`, `BASE_URL=https://openrouter.ai/api/v1`, `MODEL_ID=openai/gpt-5.4`, `MAX_OUTPUT_TOKENS=4096` | `LATCH_EXTRACTION__API_KEY` |
| Classifier | `LATCH_CLASSIFIER__MODE=llm`, `LLM_BASE_URL=https://openrouter.ai/api/v1`, `LLM_MODEL=openai/gpt-5.4` | the same key; set `LATCH_CLASSIFIER__LLM_API_KEY` only to use a different one |

- With the key line left empty, the API and worker refuse to start and name the missing setting.
- If the key is wrong or OpenRouter is down, extraction fails the job ("try again"). The classifier
  quietly falls back to keywords: a worker log line `classifier_llm_fallback` means that happened.
- Cost, measured 2026-10-19: about $0.08 for a 3-page lease (three readings of ~10k tokens
  each) plus about $0.005 for tagging; about $0.03 for a single photographed page.
- Restart the API and worker after any `.env` change; they read it only at start-up.

### Other options

Edit only the `# --- extraction ---` and `# --- classifier ---` blocks of `.env`.

**Option A: Claude login, no API key.** `.env` has these lines commented out as the fallback. It
uses the Claude Code CLI (`claude` must be on your PATH and logged in), about $0.18 per lease.
Comment out the five active OpenRouter extraction lines and the two OpenRouter classifier lines,
then uncomment:

```ini
LATCH_EXTRACTION__PROVIDER=claude-cli
LATCH_EXTRACTION__MODEL_ID=claude-cli:claude-sonnet-5-5
LATCH_EXTRACTION__TEMPERATURE=1.0
```

**Option B: an OpenAI key, directly.** Set `BASE_URL=https://api.openai.com/v1` (and the same for
`LATCH_CLASSIFIER__LLM_BASE_URL`), `MODEL_ID=gpt-5.4-2026-03-05` (and `LLM_MODEL`), then put the
`sk-...` key on the same line as above.

**Other OpenRouter models.** Change both model lines. A model must accept images and support
structured outputs. `anthropic/claude-sonnet-5.5` (~$0.09/lease) read every fixture value right;
`google/gemini-3.8-flash` (~$0.04) is untested. Never use a `~...-latest` alias: recordings and
evaluation baselines are tied to the model ID.

**Option C: no model at all (demo plumbing only).**

```ini
LATCH_EXTRACTION__MODE=stub
LATCH_CLASSIFIER__MODE=keywords
```

The stub **ignores the uploaded file** and always returns the same sample lease. Use it only
to check that the services are connected.

### Check the settings

Run this from `DTE203/`:

```powershell
.\.venv\Scripts\python.exe -c "from latch.config import Settings; s=Settings(); print(s.extraction.mode, s.extraction.provider, s.extraction.model_id, s.classifier.mode)"
```

The output should read `live openai openai/gpt-5.4 llm`.

## 2. One-time setup

You need Docker Desktop running, plus uv, Node 20+, pnpm and Tesseract (all already
installed on this machine). Word (.docx) uploads are converted by the
`gotenberg` container that `make dev-up` starts; nothing else to install. Run these from `DTE203/` in **Git Bash**:

```bash
make setup                        # Python packages + web packages
make dev-up                       # Postgres (port 5433) + MinIO (ports 9000/9001) in Docker
make migrate                      # create the database tables
make legal-ingest legal-derive    # load the Act's text for report citations (~1.5 h, once)
```

The legal ingest is **already done** in the current database. Run it again only if you
delete the Docker volume.

## 3. Start the app (three terminals)

Every time, start Docker Desktop first, then run `make dev-up` (it does nothing if the
containers are already up). Open three terminals in `DTE203/`:

| Terminal | Git Bash | PowerShell equivalent |
|---|---|---|
| 1 — API | `make api-dev` | `.\.venv\Scripts\python.exe -m uvicorn latch.api.main:app --port 8000` |
| 2 — worker | `make worker` | `.\.venv\Scripts\python.exe -m latch.jobs` |
| 3 — website | `make web-dev` | `cd web; pnpm dev` |

Then open **http://localhost:3000**. Choose a PDF or photos, optionally enter the dates
(notice, bond paid, RTBA receipt), and press **Check my lease**.

- Health check: http://127.0.0.1:8000/healthz should return `{"ok":true,...}`.
- API docs: http://127.0.0.1:8000/docs.
- The worker terminal logs every stage. A run that says `classifier_llm_fallback` means
  the LLM failed and keywords were used instead.
- To stop, press `Ctrl+C` in each terminal. `make dev-down` stops Docker.

Use **synthetic leases only**, for example
`latch/extraction/tests/fixtures/lease_weekly_3page.pdf`, which has a bond-maximum breach.

## 4. Automatic check (optional)

With all three terminals running, this drives a real browser through upload → report →
delete:

```bash
PLAYWRIGHT_CHANNEL=msedge make web-live-smoke FILE=latch/extraction/tests/fixtures/lease_weekly_scan.pdf
```

## 5. Troubleshooting

| Problem | Fix |
|---|---|
| "Something went wrong" right after **Check my lease** | The API isn't running (terminal 1), or `API_ORIGIN` points somewhere else. |
| Job stays on "extract" or fails | Look at the worker terminal. OpenRouter: a 401 means a wrong key, and a 402 means no credits left (top up at openrouter.ai). Option A: is `claude` logged in? |
| Worker log shows `invalid_samples` above 0 | The model hit the output cap: raise `LATCH_EXTRACTION__MAX_OUTPUT_TOKENS`. |
| `401 no_case` on calls to the API | `LATCH_API__COOKIE_SECURE=false` must be in `.env` when you use plain http. |
| "Section text is unavailable" in the report | The legal tables are empty: run `make legal-ingest legal-derive`. |
| Can't connect to the database | Docker Desktop isn't running, or run `make dev-up`. |
| Tests behave differently with your `.env` | They shouldn't: tests ignore `.env`. Run `make check`. |
