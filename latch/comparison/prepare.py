"""Explicit one-time public model download: python -m latch.comparison.prepare."""

import logging

import httpx

from .semantic import DEFAULT_MODEL_DIR, FILES, MODEL_ID, REVISION, verified

log = logging.getLogger(__name__)


def main() -> None:
    """Fetch pinned weights only. Does not read or upload any lease or application secret."""
    for name, digest in FILES.items():
        target = DEFAULT_MODEL_DIR / name
        if verified(target, digest):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + ".download")
        try:
            with httpx.stream(
                "GET",
                f"https://huggingface.co/{MODEL_ID}/resolve/{REVISION}/{name}",
                follow_redirects=True,
                timeout=120,
            ) as response:
                response.raise_for_status()
                with temporary.open("wb") as output:
                    for block in response.iter_bytes():
                        output.write(block)
            if not verified(temporary, digest):
                raise ValueError("model_checksum_mismatch")
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    log.info("comparison_model_ready")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
