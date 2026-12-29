# Free open models on Google Colab instead of the OpenAI/Anthropic APIs   written: 2026-10-17

Latch calls a language model in four places. Every one of them speaks the **OpenAI Chat
Completions** protocol, so any server that speaks it can stand in — including a free Google
Colab notebook running an open model.

| Where | What it does | Setting that points it somewhere else |
|---|---|---|
| `latch/extraction` (live/record mode) | reads the six lease values from painted page **images** | `LATCH_EXTRACTION__BASE_URL`, `__MODEL_ID`, `__API_KEY` |
| `latch/classifier` (`llm` mode) | tags clauses | `LATCH_CLASSIFIER__LLM_BASE_URL`, `__LLM_MODEL`, `__LLM_API_KEY` |
| `rulegen` route A | reads rule values + verbatim quotes from the Act | `LATCH_RULEGEN_ROUTE_A_PROVIDER=openai`, `LATCH_RULEGEN_ROUTE_A_BASE_URL`, `LATCH_RULEGEN_ROUTE_A_MODEL`, `LATCH_RULEGEN_ROUTE_A_API_KEY` |
| `rulegen` route B | an independent second reading (check V5) | `LATCH_RULEGEN_ROUTE_B_BASE_URL`, `LATCH_RULEGEN_ROUTE_B_MODEL` (`vendor/model`), `LATCH_RULEGEN_ROUTE_B_API_KEY` |
| `rulegen` V10 judge | NLI cross-encoder, `cross-encoder/nli-deberta-v3-base` | none needed — it already runs locally (CPU is fine) |

The extraction and classifier settings existed already. The rulegen variables were added on
2026-10-17 (`rulegen/extract_a.py`, `rulegen/extract_b.py`), together with
`LATCH_RULEGEN_REPLAY_MODEL` for rebuilding offline from recorded readings.

The server is **Ollama** on Colab's free T4 GPU. It installs in one line, quantises models to
fit in 15 GB, exposes an OpenAI-compatible API at `/v1`, and supports images and JSON-schema
structured output — everything the clients above send. vLLM is an alternative (§7).

---

## 0. Read this first: what Colab's free tier allows

Colab's FAQ (research.google.com/colaboratory/faq.html, read 2026-10-17):

- **Disallowed on all runtimes**, among others: *"file hosting, media serving, or other web
  service offerings not related to interactive compute with Colab"* and *"connecting to remote
  proxies"*.
- **Disallowed on free runtimes**: *"remote control such as SSH shells, remote desktops"* and
  *"bypassing the notebook UI to interact primarily via a web UI"*.
- Free runtimes run for **at most 12 hours**, are recycled when idle, and GPUs are *"heavily
  restricted"* (you may not get one at peak times).

That is why this guide has two modes:

| Mode | What runs where | Fits the free-tier rules? | Use it for |
|---|---|---|---|
| **A — batch inside Colab** (recommended) | Latch's own code runs *in the notebook* against `localhost`; results (cassettes) are downloaded and committed | yes — it is interactive compute in the notebook | rulegen route A/B readings, recording extraction cassettes, re-scoring the classifier |
| **B — live tunnel** | the notebook exposes its model server to your laptop through a Cloudflare tunnel; your local API/worker calls it | **risky** — a server reached from outside is a "web service", and a tunnel can count as a proxy; Google may end the runtime | short development sessions only, synthetic leases only |

For anything longer-lived than an afternoon of testing, use mode A, a paid Colab plan, Kaggle
notebooks (check their current terms first), or Ollama on your own machine (§8).

**Privacy.** Whatever you send to Colab leaves your machine and is processed by Google in a
region you don't choose (`docs/PRIVACY.md` §6, APP 8). Send **synthetic documents only** — the
fixtures in `latch/extraction/tests/fixtures/` and `corpus/out/`. Never a real lease.

---

## 1. Choose models

Every model below is open-weight, downloads through Ollama, and fits a T4 (15 GB) at the
default 4-bit quantisation with a 16k context:

| Job | Recommended | Smaller / faster | Notes |
|---|---|---|---|
| Extraction (needs **vision**) | `qwen2.5vl:7b` (~6 GB) | `qwen2.5vl:3b`, `gemma3:4b` | reads page images; temperature 0.2, 3 samples |
| Classifier (`llm` mode) | `qwen2.5:7b` | `qwen2.5:3b` | text only, one call per lease |
| rulegen route A | `qwen2.5:7b` (Alibaba) | — | needs JSON-schema output and a long context |
| rulegen route B | `gemma3:12b` (Google) | `phi4` (Microsoft, 14B) | **must be a different company from route A** — `Pipeline.run_all` refuses otherwise (V5) |

Two cautions:

- **Small open models read law less reliably than GPT-5.5 or Claude.** The verification stack is
  built for this: if route A wobbles between samples, V4 fails; if routes A and B disagree, V5
  fails, and the rule stays **off**. A weak model makes rules *pending*, not *wrong*. Expect fewer
  enabled rules than the GPT/Gemini readings gave.
- **Changing route A's model re-reads the whole Act** (the model is part of every cassette key),
  and the pack is rebuilt from the new readings. Team sign-offs in `rulegen/certifications.yaml`
  survive only if the new model reads exactly the same values. Do this deliberately, not by
  accident: keep the committed GPT-5.5 cassettes and rebuild offline with
  `LATCH_RULEGEN_REPLAY_MODEL=gpt-5.5-2026-04-23` (§5.4) unless you mean to change readers.

---

## 2. One-time preparation on your laptop

1. **Zip the repository** without the heavy or private parts (exclude `.venv/`, `web/node_modules/`,
   `.env`, `corpus/out/`):

   ```powershell
   # from the folder that CONTAINS DTE203
   tar --exclude=DTE203/.venv --exclude=DTE203/web/node_modules --exclude=DTE203/.env `
       --exclude=DTE203/corpus/out -a -c -f latch-repo.zip DTE203
   ```

   (Or clone inside Colab with a GitLab personal access token: `git clone
   https://oauth2:<TOKEN>@git.infotech.monash.edu/<group>/<project>.git` — never paste the token
   into a shared notebook.)

2. **Upload `latch-repo.zip` to your Google Drive** (for example `MyDrive/latch/`). It includes
   `data/legal/raw/` (93 MB of legislation, gitignored, needed by rulegen) and, if you have run
   rulegen before, `rulegen/out/sections/` — the parsed-corpus cache, which saves about an hour of
   DOCX parsing in Colab.

3. **Pick a token** for mode B (any long random string), e.g. `python -c "import secrets;
   print(secrets.token_urlsafe(32))"`. Mode A doesn't need one.

---

## 3. Start the server in Colab (both modes)

Open `docs/notes/latch_colab_server.ipynb` in Colab (File → Upload notebook), or paste these
cells into a new notebook. **Runtime → Change runtime type → T4 GPU.**

```python
# Cell 1 — check the GPU
!nvidia-smi --query-gpu=name,memory.total --format=csv
```

```python
# Cell 2 — install and start Ollama (listens on 127.0.0.1:11434)
!apt-get -qq install -y zstd > /dev/null
!curl -fsSL https://ollama.com/install.sh | sh
import os, subprocess, time
env = {**os.environ, "OLLAMA_KEEP_ALIVE": "2h", "OLLAMA_MAX_LOADED_MODELS": "2"}
server = subprocess.Popen(["ollama", "serve"], env=env,
                          stdout=open("/content/ollama.log", "w"), stderr=subprocess.STDOUT)
time.sleep(5)
!curl -s http://127.0.0.1:11434/api/version
```

```python
# Cell 3 — pull the models and give each a 16k context window.
# Ollama's default context is too short for rulegen's prompts (several sections of the Act),
# and its OpenAI-compatible endpoint has no per-request context setting, so the context goes
# into a derived model. Name it "<family>-...": rulegen tells companies apart by that prefix.
MODELS = {                       # derived name   <- base model
    "qwen2.5-7b-latch":   "qwen2.5:7b",     # route A + classifier
    "qwen2.5vl-7b-latch": "qwen2.5vl:7b",   # extraction (vision)
    "gemma3-12b-latch":   "gemma3:12b",     # route B (a different company)
}
for name, base in MODELS.items():
    !ollama pull {base}
    open(f"/content/{name}.Modelfile", "w").write(f"FROM {base}\nPARAMETER num_ctx 16384\n")
    !ollama create {name} -f /content/{name}.Modelfile
!ollama list
```

```python
# Cell 4 — smoke test: JSON-schema structured output through the OpenAI-compatible endpoint
import json, urllib.request
body = {
  "model": "qwen2.5-7b-latch",
  "messages": [{"role": "user", "content": "The bond is $3,500. Return it."}],
  "response_format": {"type": "json_schema", "json_schema": {"name": "t", "strict": True,
      "schema": {"type": "object", "properties": {"bond": {"type": "string"}},
                 "required": ["bond"], "additionalProperties": False}}},
}
req = urllib.request.Request("http://127.0.0.1:11434/v1/chat/completions",
                             data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
print(json.load(urllib.request.urlopen(req))["choices"][0]["message"]["content"])
```

You should see `{"bond": "$3,500"}` (or similar valid JSON). If it is not valid JSON, update
Ollama (re-run cell 2's install line); JSON-schema output needs a recent version.

---

## 4. Mode A — run Latch's model jobs inside the notebook (recommended)

```python
# Cell 5 — unpack the repo from Drive and install the Python environment
from google.colab import drive
drive.mount("/content/drive")
!cd /content && unzip -q -o /content/drive/MyDrive/latch/latch-repo.zip
%cd /content/DTE203
!pip -q install uv
!uv sync --frozen --group legal --group rulegen --group extraction --group privacy
```

### 4.1 rulegen route A (re-read the Act with an open model)

```python
# Cell 6
import os
os.environ.update({
  "LATCH_RULEGEN_ROUTE_A_PROVIDER": "openai",
  "LATCH_RULEGEN_ROUTE_A_BASE_URL": "http://127.0.0.1:11434/v1",
  "LATCH_RULEGEN_ROUTE_A_MODEL":    "qwen2.5-7b-latch",
})
!uv run python -m rulegen extract --mode api      # 3 samples per interval -> rulegen/cassettes/
```

### 4.2 rulegen route B (the independent reading)

```python
# Cell 7 — the model id needs a "vendor/" prefix; it routes the call and names the company
os.environ.update({
  "LATCH_RULEGEN_ROUTE_B_BASE_URL": "http://127.0.0.1:11434/v1",
  "LATCH_RULEGEN_ROUTE_B_MODEL":    "google/gemma3-12b-latch",
})
!uv run python -m rulegen extract-b --mode live   # -> rulegen/cassettes/b/
```

### 4.3 Rebuild and verify in the notebook

```python
# Cell 8 — the whole pipeline from the new cassettes (no further model calls).
# Replay looks route A up under LATCH_RULEGEN_REPLAY_MODEL; route B under ROUTE_B_MODEL.
# The route A/B base URLs are removed so nothing calls the server by accident.
os.environ["LATCH_RULEGEN_REPLAY_MODEL"] = os.environ["LATCH_RULEGEN_ROUTE_A_MODEL"]
for key in ("LATCH_RULEGEN_ROUTE_A_BASE_URL", "LATCH_RULEGEN_ROUTE_B_BASE_URL"):
    os.environ.pop(key, None)
!uv run python -m rulegen all --mode session --route-b replay
!uv run python -m rulegen verify
!uv run python -m rulegen independent
```

### 4.4 Record extraction cassettes for the app and the evaluation harness

```python
# Cell 9 — run the real extractor over the synthetic fixtures and record every response
os.environ.update({
  "LATCH_EXTRACTION__MODE": "record",
  "LATCH_EXTRACTION__BASE_URL": "http://127.0.0.1:11434/v1",
  "LATCH_EXTRACTION__MODEL_ID": "qwen2.5vl-7b-latch",
  "LATCH_EXTRACTION__API_KEY": "unused",
})
!uv run pytest -q -m network latch/extraction/tests/test_openai_client.py
```

(The `network` smoke test calls the live client; a fuller recording script belongs to the
evaluation harness, Phase 3 in `docs/plans/IMPLEMENTATION_PHASES.md`.)

### 4.5 Bring the results home

```python
# Cell 10 — zip what changed and download it
!cd /content/DTE203 && zip -qr /content/latch-results.zip rulegen/cassettes rulegen/out latch/rules/pack latch/rules/tests/golden latch/evaluation/fixtures/vlm docs/LEGAL_REVIEW.md
from google.colab import files; files.download("/content/latch-results.zip")
```

Unzip over your local checkout, then run the offline checks locally:

```powershell
uv run python -m rulegen verify --pack-only
uv run pytest rulegen latch/rules tests/architecture -q
```

Review the pack diff before committing. A rule's `enabled` flag can change in either direction
when the reader changes.

---

## 5. Mode B — a live tunnel from your laptop to the notebook (development only)

Reread §0 first. The tunnel puts an **authenticating proxy** in front of Ollama, because a
Cloudflare quick-tunnel URL is public.

```python
# Cell 11 — a bearer-token proxy on :8080 that forwards to Ollama
TOKEN = "paste-your-long-random-token"
open("/content/proxy.py", "w").write(f'''
from aiohttp import web, ClientSession, ClientTimeout
TOKEN, UPSTREAM = {TOKEN!r}, "http://127.0.0.1:11434"
async def handle(request):
    if request.headers.get("Authorization") != "Bearer " + TOKEN:
        return web.json_response({{"error": "unauthorised"}}, status=401)
    async with ClientSession(timeout=ClientTimeout(total=900)) as s:
        async with s.request(request.method, UPSTREAM + request.rel_url.path_qs,
                             data=await request.read(),
                             headers={{"Content-Type": request.headers.get("Content-Type", "application/json")}}) as r:
            return web.Response(body=await r.read(), status=r.status, content_type=r.content_type)
app = web.Application(client_max_size=64 * 1024 * 1024)   # 6 page images fit easily
app.router.add_route("*", "/{{tail:.*}}", handle)
web.run_app(app, host="127.0.0.1", port=8080)
''')
import subprocess, sys
proxy = subprocess.Popen([sys.executable, "/content/proxy.py"],
                         stdout=open("/content/proxy.log", "w"), stderr=subprocess.STDOUT)
```

```python
# Cell 12 — a Cloudflare quick tunnel (no account needed); prints an https://...trycloudflare.com URL
!wget -q https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -O /content/cloudflared
!chmod +x /content/cloudflared
tunnel = subprocess.Popen(["/content/cloudflared", "tunnel", "--url", "http://127.0.0.1:8080"],
                          stdout=open("/content/tunnel.log", "w"), stderr=subprocess.STDOUT)
import re, time
for _ in range(30):
    time.sleep(2)
    m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", open("/content/tunnel.log").read())
    if m: print(m.group(0)); break
```

On your laptop, put the URL and token in `DTE203/.env` (never commit it):

```dotenv
# --- extraction ---  (vision model)
LATCH_EXTRACTION__MODE=live
LATCH_EXTRACTION__BASE_URL=https://<random>.trycloudflare.com/v1
LATCH_EXTRACTION__MODEL_ID=qwen2.5vl-7b-latch
LATCH_EXTRACTION__API_KEY=<your token>
LATCH_EXTRACTION__TIMEOUT_S=180          # a T4 is slower than OpenAI

# --- classifier ---
LATCH_CLASSIFIER__MODE=llm
LATCH_CLASSIFIER__LLM_BASE_URL=https://<random>.trycloudflare.com/v1
LATCH_CLASSIFIER__LLM_MODEL=qwen2.5-7b-latch
LATCH_CLASSIFIER__LLM_API_KEY=<your token>
```

Check from your laptop before starting the app:

```powershell
curl.exe -s https://<random>.trycloudflare.com/v1/models -H "Authorization: Bearer <your token>"
```

Then run the API and worker as usual (`uv run uvicorn latch.api.main:app`, `uv run python -m
latch.jobs`) and upload `latch/extraction/tests/fixtures/lease_weekly_3page.pdf`. The URL changes
every time the tunnel restarts; update `.env` and restart the worker.

The same `.env` lines work for rulegen route A/B through the tunnel:
`LATCH_RULEGEN_ROUTE_A_BASE_URL=https://<random>.trycloudflare.com/v1`,
`LATCH_RULEGEN_ROUTE_A_API_KEY=<your token>` (and the route B equivalents). Mode A is still the
better way to do this.

---

## 6. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `CUDA` / no GPU in cell 1 | free GPUs are rationed | try later, or run the 3b/4b models on CPU (slow) |
| model output cut off, schema errors | context too short | use the derived `*-latch` models (16k context, cell 3), not the base names |
| `VlmUnavailable` after retries | T4 too slow for 60 s | raise `LATCH_EXTRACTION__TIMEOUT_S` to 180–300 |
| route B: "same company" error | A and B are both Qwen (or both Google) | use different families (Qwen vs Gemma/Phi) |
| everything 401 through the tunnel | token mismatch | the `API_KEY` setting is sent as `Authorization: Bearer …` |
| runtime disconnected | 12 h limit, idle, or the policy above | restart from cell 2; models re-download (put them on Drive to save time: `OLLAMA_MODELS=/content/drive/MyDrive/ollama`) |
| extraction values all go to the student | the model returned non-JSON or a different value per sample | expected with small models: agreement < 1.0 → confidence < 0.85 → the gate asks the student. Try the 7b model, or temperature 0 |

## 7. vLLM instead of Ollama

vLLM's OpenAI server (`vllm serve Qwen/Qwen2.5-7B-Instruct-AWQ --dtype half --max-model-len
16384 --api-key <token>`) is faster at batched inference and supports `response_format`
JSON schema natively. On a T4, use `--dtype half` (no bfloat16) and an AWQ-quantised model, and
check that the vLLM version you install still supports compute capability 7.5. The model id the
app sends is then the Hugging Face id (e.g. `Qwen/Qwen2.5-7B-Instruct-AWQ`); rulegen maps
`Qwen/...` to Alibaba for V5.

## 8. No Colab: run Ollama on your own computer

The same settings work against `http://127.0.0.1:11434/v1` on your laptop. The MX230 has 2 GB
of VRAM, too little for 7B models, so Ollama falls back to the CPU: use `qwen2.5:3b` /
`qwen2.5vl:3b` and expect minutes per extraction. Nothing leaves your machine, which also sidesteps
the privacy caveat.
