# Phase 5 — running the embedding model on the NVIDIA MX230            written: 2026-10-05

Phase 5 (retrieval) turns every legal section into a vector with the embedding model
`sentence-transformers/all-MiniLM-L6-v2`, so "can the landlord keep my bond?" can find s 31
even when the words differ. That model runs on **PyTorch**. This file installs a PyTorch that
can use your graphics card, checks it really works, and says what to do if it doesn't.

## Before you start: what the GPU will and won't do

- **It is optional.** The CPU gives the **same vectors** (step 4 checks this). The GPU only
  makes the one-off indexing of the legal corpus faster. Searching embeds one short query at a
  time, and the CPU handles that in a few milliseconds.
- **Expect a modest speed-up**, roughly 2–4× on this model. The MX230 is an entry-level
  laptop chip with 2 GB of memory. Step 4 measures the real figure on your machine.
- **The download is big:** about **2.6 GB** for PyTorch with CUDA (a CPU-only PyTorch is about
  0.2 GB). Allow about **6 GB free disk** in total, including uv's cache.

## Your machine (checked 2026-10-05)

| | value | meaning |
|---|---|---|
| GPU | NVIDIA GeForce MX230, 2048 MiB | 2 GB is plenty for MiniLM (it needs about 0.3 GB) |
| compute capability | **6.1** ("Pascal", `sm_61`) | the deciding fact, see next row |
| driver | 581.80, supports CUDA up to 13.0 | new enough; **no CUDA Toolkit install is needed** (PyTorch ships its own CUDA runtime) |
| Python | 3.12.13 (the project's `.venv`) | PyTorch wheels exist for it |

**Why not the newest PyTorch build?** Its default build is for CUDA 13, and CUDA 13 dropped
Pascal cards like yours. It would install fine and then fail with *"no kernel image is
available for execution on the device"*. So we take PyTorch's **CUDA 12.6** build. The newest
one for your Python is `torch 2.14.1+cu126` (checked on download.pytorch.org today). If that
build turns out not to include `sm_61`, step 2 has a fallback: the **CUDA 11.8** build,
`torch 2.7.1+cu118`, which supports Pascal.

## Step 1 — confirm the driver sees the card

Open PowerShell in the repository folder (`DTE203`) and run:

```powershell
nvidia-smi
```

You should see `NVIDIA GeForce MX230` and `Driver Version: 581.80` (or newer). If the command
is not found, install the latest **GeForce Game Ready or Studio driver** for the MX230 from
nvidia.com/drivers, restart, and try again.

## Step 2 — install PyTorch with CUDA 12.6

```powershell
uv pip install "torch==2.14.1" --index-url https://download.pytorch.org/whl/cu126
```

This downloads about 2.6 GB, so it takes a while. Then check it:

```powershell
python docs/notes/gpu_check.py
```

**Expected:** `GPU: NVIDIA GeForce MX230, compute capability 6.1 (sm_61)`, `sm_61` in the
"supports" list, `matrix multiply on the GPU: ok`, then
`PASS (steps 1-3): the GPU is usable by PyTorch.`

**If it says `this torch build has no kernels for sm_61`**, swap to the CUDA 11.8 build
(about 2.8 GB) and run the check again:

```powershell
uv pip install "torch==2.7.1" --index-url https://download.pytorch.org/whl/cu118 --reinstall-package torch
python docs/notes/gpu_check.py
```

## Step 3 — install the embedding library and BM25

```powershell
uv pip install sentence-transformers rank-bm25
```

uv keeps the CUDA PyTorch you installed in step 2, because it already satisfies
sentence-transformers. Step 4 confirms that it did.

## Step 4 — the real test: the model on the GPU vs the CPU

```powershell
python docs/notes/gpu_check.py
```

The first run downloads the model, about 90 MB, into `%USERPROFILE%\.cache\huggingface`. It
then embeds 512 made-up sentences twice, once on the CPU and once on the GPU, and prints
something like:

```
model: sentence-transformers/all-MiniLM-L6-v2, 512 sentences, batch 64
  CPU : 4.10 s  (125 sentences/s)
  GPU : 1.30 s  (394 sentences/s)
  GPU speed-up: 3.2x, peak GPU memory 260 MiB
  same answers: largest difference 3.1e-07, lowest cosine 1.000000

PASS: the MX230 runs the embedding model and gives the same vectors as the CPU.
```

(Your numbers will differ; those above are illustrative only.)

**Result on this machine, 2026-10-05:** `torch 2.14.1+cu126` includes `sm_61`, so the cu118
fallback was not needed. CPU 3.22 s (159/s), GPU 1.02 s (502/s): **3.2× speed-up**, peak GPU
memory 129 MiB, largest difference 2.3e-07, lowest cosine 1.000000. **PASS.** When you see `PASS`, tell
Claude **"GPU ready"** and paste the four result lines. The Phase 5 code will use the GPU
automatically when one is available (a `device: "auto"` retrieval setting), and fall back to
the CPU otherwise.

## Things that will break it — avoid these

- **Don't run `make setup`, `uv sync` or `uv sync --all-groups` afterwards.** They reinstall
  the PyTorch from `uv.lock`, which on Windows is the CPU-only build, and that silently
  undoes step 2. (The brief forbids `uv sync` for Bundle B anyway.) If it happens, repeat
  step 2.
- **Don't add torch to `pyproject.toml`.** These installs touch only `.venv`. `uv.lock` and
  `pyproject.toml` stay as they are. The `retrieval` dependency group already lists
  `sentence-transformers` and `rank-bm25`, so integration needs no change for them.

## If something goes wrong

| message | cause | fix |
|---|---|---|
| `this is the CPU-only build of torch` | step 3 or a sync replaced the CUDA build | repeat step 2 |
| `CUDA not available` | driver missing or too old, or the GPU is switched off | step 1; in Windows *Settings → Display → Graphics*, make sure the NVIDIA GPU isn't disabled |
| `no kernel image is available for execution on the device` | a torch build without `sm_61` | the cu118 fallback in step 2 |
| `CUDA out of memory` | another app is holding GPU memory, or the batch is too big | close games and video apps; Phase 5's indexer lowers its batch size (64 → 16) on its own |
| `CPU and GPU vectors disagree` | should not happen | send Claude the full output; Phase 5 will stay on the CPU |
| download stops part-way | network | re-run the same command; uv resumes from its cache |
| `To support symlinks on Windows, you either need to activate Developer Mode…` | Hugging Face's cache prefers symlinks | harmless: it copies the files instead (uses a little more disk). Ignore it. |

## Free the space again (optional)

After a successful install, uv's download cache can be cleared (about 2.6 GB):

```powershell
uv cache clean torch
```

To remove everything this file installed:

```powershell
uv pip uninstall torch sentence-transformers transformers tokenizers safetensors huggingface-hub rank-bm25
```

## Bonus: the V10 judge can now run locally

The Phase 4 NLI judge (`cross-encoder/nli-deberta-v3-base`, about 0.7 GB) also runs on
PyTorch and fits in 2 GB. With step 3 done, rulegen can produce V10's judgments on this machine
instead of in Colab. This is not needed now, since the Colab cassettes are committed, but it
helps if a quote ever changes.
