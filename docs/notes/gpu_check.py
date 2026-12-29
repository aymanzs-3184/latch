"""Check that PyTorch can use the NVIDIA MX230 for Phase 5's embedding model.

Instructions: docs/notes/gpu-setup.md. Run it with
    python docs/notes/gpu_check.py      (with .venv activated)

Steps 1-3 need only torch; step 4 also needs sentence-transformers. Exit code 0 = the GPU is
usable, 1 = it is not (Phase 5 then runs on the CPU, which is slower but gives the same results).
Nothing here reads lease or legal text: the benchmark uses generated sentences.
"""

from __future__ import annotations

import importlib.util
import sys
import time

MODEL = "sentence-transformers/all-MiniLM-L6-v2"  # = RetrievalSettings.embedding_model
N_SENTENCES = 512
# Rounding between CPU and GPU kernels moves a cosine by ~1e-6; anything bigger is a bug.
MIN_COSINE = 0.9999


def say(message: str = "") -> None:
    sys.stdout.write(message + "\n")


def fail(message: str) -> int:
    say()
    say(f"FAIL: {message}")
    return 1


def check_torch() -> str | None:
    """Steps 1-3: the CUDA build of torch sees the card and was compiled for it. None = ok."""
    try:
        import torch  # noqa: PLC0415 — optional; the point of the script is to test for it
    except ImportError:
        return "torch is not installed (step 2 of the instructions)"
    say(f"torch {torch.__version__}, built for CUDA {torch.version.cuda}")
    if torch.version.cuda is None:
        return "this is the CPU-only build of torch; reinstall from the cu126 index (step 2)"
    if not torch.cuda.is_available():
        return "CUDA not available: check `nvidia-smi` works and the driver is installed"
    major, minor = torch.cuda.get_device_capability(0)
    arch = f"sm_{major}{minor}"
    built_for = torch.cuda.get_arch_list()
    free, total = torch.cuda.mem_get_info(0)
    say(f"GPU: {torch.cuda.get_device_name(0)}, compute capability {major}.{minor} ({arch})")
    say(f"memory: {free / 2**20:.0f} MiB free of {total / 2**20:.0f} MiB")
    say(f"this torch build supports: {' '.join(built_for)}")
    if arch not in built_for:
        return (
            f"this torch build has no kernels for {arch}. Use the fallback in step 2 "
            "(cu118 / torch 2.7.1), which still includes Pascal cards."
        )
    a = torch.randn(1024, 1024, device="cuda")
    total_sum = (a @ a.T).sum().item()
    torch.cuda.synchronize()
    say(f"matrix multiply on the GPU: ok ({total_sum:.1f})")
    return None


def check_model() -> str | None:
    """Step 4: the embedding model on CPU and GPU — same vectors, and how much faster."""
    import torch  # noqa: PLC0415 — check_torch() has already shown it imports
    from sentence_transformers import SentenceTransformer  # noqa: PLC0415 — optional

    sentences = [
        f"Section {i}: a residential rental provider must give notice of {i % 90 + 1} days "
        f"before the rent payable under agreement number {i} is increased."
        for i in range(N_SENTENCES)
    ]
    timings: dict[str, float] = {}
    vectors = {}
    for device in ("cpu", "cuda"):
        model = SentenceTransformer(MODEL, device=device)
        model.encode(sentences[:16])  # warm-up: loads kernels, not timed
        torch.cuda.reset_peak_memory_stats()
        torch.cuda.synchronize()
        start = time.perf_counter()
        vectors[device] = model.encode(
            sentences, batch_size=64, normalize_embeddings=True, convert_to_tensor=True
        ).cpu()
        torch.cuda.synchronize()
        timings[device] = time.perf_counter() - start
        del model
    peak = torch.cuda.max_memory_allocated() / 2**20  # the GPU pass ran last

    diff = (vectors["cpu"] - vectors["cuda"]).abs().max().item()
    cosine = (vectors["cpu"] * vectors["cuda"]).sum(dim=1).min().item()
    cpu_s, gpu_s = timings["cpu"], timings["cuda"]
    say()
    say(f"model: {MODEL}, {N_SENTENCES} sentences, batch 64")
    say(f"  CPU : {cpu_s:.2f} s  ({N_SENTENCES / cpu_s:.0f} sentences/s)")
    say(f"  GPU : {gpu_s:.2f} s  ({N_SENTENCES / gpu_s:.0f} sentences/s)")
    say(f"  GPU speed-up: {cpu_s / gpu_s:.1f}x, peak GPU memory {peak:.0f} MiB")
    say(f"  same answers: largest difference {diff:.1e}, lowest cosine {cosine:.6f}")
    if cosine < MIN_COSINE:
        return "CPU and GPU vectors disagree more than rounding explains"
    return None


def main() -> int:
    problem = check_torch()
    if problem:
        return fail(problem)
    if importlib.util.find_spec("sentence_transformers") is None:
        say()
        say("sentence-transformers not installed yet: skipping the model test (step 3).")
        say("PASS (steps 1-3): the GPU is usable by PyTorch.")
        return 0
    problem = check_model()
    if problem:
        return fail(problem)
    say()
    say("PASS: the MX230 runs the embedding model and gives the same vectors as the CPU.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
