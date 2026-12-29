"""Text-layer sidecars for the image-only corpus tiers, read by the real `TextLayer`.

    python -m latch.evaluation.sidecars            # every scan/photo case without a sidecar
    python -m latch.evaluation.sidecars --force    # re-read them all
    python -m latch.evaluation.sidecars --tier scan

The corpus writes `<case>.pages.json` for the clean tier itself (its text layer is exact by
construction). A scan or a photo has no text layer: what any reader gets from it is OCR, so its
sidecar must be what the **production** reader (`latch.extraction.build_text_layer`, i.e.
tesseract after deskew) returns — otherwise privacy's recall test would measure redaction on
text no real upload produces. The corpus may not import extraction; evaluation may, so this
lives here (IMPLEMENTATION_PHASES P4.2).

Needs tesseract on PATH (or `LATCH_EXTRACTION__TESSERACT_CMD`). Without it `TextLayer` degrades
to empty pages, which would silently empty every sidecar, so this refuses to run instead.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import shutil
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from pydantic import TypeAdapter

from corpus.schema import ManifestCase
from latch.config import Settings
from latch.contracts import DocumentRef, PageText
from latch.extraction import build_text_layer

log = logging.getLogger(__name__)

PAGES: Final = TypeAdapter(list[PageText])
NS: Final = uuid.UUID("5f6c1b8e-2d1a-4f8e-9a51-3c0e7b1d2a40")  # evaluation document ids
OCR_TIERS: Final = ("scan", "photo")


def sidecar_path(corpus_out: Path, case: ManifestCase) -> Path:
    """Where the recall test (and the harness) look for a case's text layer."""
    return corpus_out / f"{Path(case.document).stem}.pages.json"


def load_manifest(path: Path) -> list[ManifestCase]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [ManifestCase.model_validate_json(line) for line in lines if line.strip()]


def reader_settings(s: Settings) -> Settings:
    """`s` with extraction out of stub mode, so `build_text_layer` returns the real reader.

    Only the text layer is built from it; no model client is created.
    """
    if s.extraction.mode != "stub":
        return s
    return s.model_copy(update={"extraction": s.extraction.model_copy(update={"mode": "replay"})})


def _tesseract_available(s: Settings) -> bool:
    cmd = s.extraction.tesseract_cmd or "tesseract"
    return Path(cmd).is_file() or shutil.which(cmd) is not None


async def write_sidecars(
    cases: Sequence[ManifestCase], s: Settings, *, force: bool = False, workers: int | None = None
) -> list[Path]:
    """OCR every case's PDF with the production reader and write its sidecar. Returns paths."""
    reader = build_text_layer(reader_settings(s))
    out_dir = Path(s.evaluation.corpus_out)
    todo = [c for c in cases if force or not sidecar_path(out_dir, c).is_file()]
    gate = asyncio.Semaphore(workers or max(1, (os.cpu_count() or 2) - 1))
    written: list[Path] = []

    async def one(case: ManifestCase) -> None:
        async with gate:
            data = (out_dir / case.document).read_bytes()
            doc = DocumentRef(
                document_id=uuid.uuid5(NS, case.case_id),
                case_id=uuid.uuid5(NS, case.base_id),
                raw_key="",
                content_type=case.content_type,
                sha256=case.document_sha256,
            )
            rendered = await reader.read(doc, data)
            path = sidecar_path(out_dir, case)
            path.write_bytes(PAGES.dump_json(list(rendered.pages), indent=1) + b"\n")
            written.append(path)
            log.info("sidecar %s (%d pages)", path.name, len(rendered.pages))

    await asyncio.gather(*(one(c) for c in todo))
    return sorted(written)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m latch.evaluation.sidecars")
    parser.add_argument("--tier", choices=OCR_TIERS, action="append")
    parser.add_argument("--force", action="store_true", help="re-read cases that have one")
    parser.add_argument("--workers", type=int)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")

    s = Settings()
    if not _tesseract_available(s):
        log.error("tesseract not found: install it or set LATCH_EXTRACTION__TESSERACT_CMD")
        return 2
    tiers = set(args.tier or OCR_TIERS)
    cases = [c for c in load_manifest(Path(s.evaluation.manifest_path)) if c.tier in tiers]
    written = asyncio.run(write_sidecars(cases, s, force=args.force, workers=args.workers))
    summary = {t: sum(1 for c in cases if c.tier == t) for t in sorted(tiers)}
    log.info("wrote %d sidecars; cases per tier: %s", len(written), json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
