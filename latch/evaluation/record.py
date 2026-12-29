"""Record VLM extraction cassettes for the corpus (IMPLEMENTATION_PHASES P5.2).

    python -m latch.evaluation.record                     # clean tier, CI subset (60 cases)
    python -m latch.evaluation.record --subset all        # every clean case
    python -m latch.evaluation.record --tier scan --limit 5
    python -m latch.evaluation.record --summary-only      # re-score what is recorded, no calls

Each case goes through the production path, in-process: text layer -> redaction -> painted
page images -> `VlmExtractor` in **record** mode (`build_extractor`), which writes one cassette
per sample under `LATCH_EXTRACTION__CASSETTE_DIR` (default `latch/evaluation/fixtures/vlm/`).
A case whose cassettes already replay is not sent again, so a run that stops part-way resumes.

The model is whatever `LATCH_EXTRACTION__PROVIDER` / `__MODEL_ID` (/ `__BASE_URL` / `__API_KEY`)
name. The committed clean-tier cassettes (2026-10-18) are **Claude Opus 5.5 through the Claude
Code CLI** (`RECORDED_MODEL_ID`, `vlm.claude_cli_client`), three fresh tool-less sessions per
lease at the CLI's fixed temperature 1.0 (`RECORDED_TEMPERATURE`), with prompt `extract_v1`
(`RECORDED_PROMPT_VERSION`; the default is now `extract_v2`, D32); replay needs the same three
settings (`LATCH_EXTRACTION__PROMPT_VERSION=extract_v1`). Synthetic leases only. Any other model
works the same way (e.g. `qwen2.5vl-7b-latch`
on a local Ollama, provider `openai` with `__BASE_URL`), into its own cassettes.

    LATCH_EXTRACTION__PROVIDER=claude-cli LATCH_EXTRACTION__MODEL_ID=claude-cli:claude-opus-5-5 \
    LATCH_EXTRACTION__TEMPERATURE=1.0 python -m latch.evaluation.record --subset all

Every run also writes `recording-summary.json` next to the cassettes: per case, which fields the
model got right (unassisted, against `truth_fields`), its confidence, and which fields the
gate would send to the student. That is a first accuracy number, not the evaluation harness's
(P3): no rules, no timeline, no CI gate.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import time
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Final

from corpus.schema import ManifestCase
from latch.config import Settings
from latch.contracts import DocumentRef, FieldName, LeaseExtraction
from latch.evaluation.sidecars import load_manifest
from latch.extraction import build_extractor, build_text_layer
from latch.extraction.errors import CassetteMissing, NotALease, VlmUnavailable
from latch.privacy import build_redactor

log = logging.getLogger(__name__)

NS: Final = uuid.UUID("5f6c1b8e-2d1a-4f8e-9a51-3c0e7b1d2a40")  # same as sidecars.py
SUMMARY_NAME: Final = "recording-summary.json"
# What the committed cassettes in latch/evaluation/fixtures/vlm/ were recorded with (all three
# are part of every cassette key, so replay must use exactly these).
RECORDED_MODEL_ID: Final = "claude-cli:claude-opus-5-5"
RECORDED_TEMPERATURE: Final = 1.0
RECORDED_PROMPT_VERSION: Final = "extract_v1"


@dataclass
class CaseRecord:
    """What one case's recording says about the model (no document text, no values)."""

    case_id: str
    tier: str
    status: str  # recorded | replayed | not_a_lease | vlm_unavailable | cassette_missing
    correct: list[str] = field(default_factory=list)
    wrong: list[str] = field(default_factory=list)
    gated: list[str] = field(default_factory=list)  # confidence below the gate
    seconds: float = 0.0


def with_mode(s: Settings, mode: str) -> Settings:
    return s.model_copy(update={"extraction": s.extraction.model_copy(update={"mode": mode})})


def select(
    cases: Sequence[ManifestCase], *, tier: str, subset: str, limit: int | None
) -> list[ManifestCase]:
    """The cases to record, in manifest order: one tier, the CI subset or all, at most `limit`."""
    chosen = [c for c in cases if c.tier == tier and (subset == "all" or c.ci_subset)]
    return chosen[:limit] if limit is not None else chosen


def score(case: ManifestCase, x: LeaseExtraction, threshold: float) -> CaseRecord:
    """Unassisted field accuracy: the model's canonical value against the manifest's truth."""
    rec = CaseRecord(case_id=case.case_id, tier=case.tier, status="")
    for name in FieldName:
        f = x.fields[name]
        truth = case.truth_fields.get(name)
        (rec.correct if f.value == truth else rec.wrong).append(name.value)
        if f.source == "model" and f.confidence < threshold:
            rec.gated.append(name.value)
    return rec


async def record_case(case: ManifestCase, s: Settings, *, replay_only: bool) -> CaseRecord:
    """One case through text layer -> redaction -> extraction; records only what is missing."""
    data = (Path(s.evaluation.corpus_out) / case.document).read_bytes()
    doc = DocumentRef(
        document_id=uuid.uuid5(NS, case.case_id),
        case_id=uuid.uuid5(NS, case.base_id),
        raw_key="",
        content_type=case.content_type,
        sha256=case.document_sha256,
    )
    started = time.monotonic()
    rendered = await build_text_layer(with_mode(s, "replay")).read(doc, data)
    redactor = build_redactor(s)
    redacted = redactor.redact(rendered.pages)
    images = redactor.paint(rendered.page_images_png, redacted)

    async def run(mode: str) -> LeaseExtraction:
        return await build_extractor(with_mode(s, mode)).extract(doc, images, redacted.pages)

    status = "replayed"
    try:
        try:
            x = await run("replay")
        except CassetteMissing:
            if replay_only:
                return CaseRecord(case.case_id, case.tier, "cassette_missing")
            status = "recorded"
            x = await run("record")
    except NotALease:
        return CaseRecord(case.case_id, case.tier, "not_a_lease", seconds=_since(started))
    except VlmUnavailable:
        return CaseRecord(case.case_id, case.tier, "vlm_unavailable", seconds=_since(started))
    rec = score(case, x, s.extraction.confidence_threshold)
    rec.status = status
    rec.seconds = _since(started)
    return rec


def _since(started: float) -> float:
    return round(time.monotonic() - started, 1)


def summarise(records: Sequence[CaseRecord], *, model_id: str) -> dict[str, object]:
    """Totals per field and overall, plus every case's record."""
    per_field = {
        n.value: {
            "correct": sum(n.value in r.correct for r in records),
            "gated": sum(n.value in r.gated for r in records),
        }
        for n in FieldName
    }
    scored = [r for r in records if r.status in ("recorded", "replayed")]
    pairs = len(scored) * len(FieldName)
    right = sum(len(r.correct) for r in scored)
    confident_wrong = sum(len(set(r.wrong) - set(r.gated)) for r in scored)
    return {
        "model_id": model_id,
        "cases": len(records),
        "scored": len(scored),
        "field_accuracy": round(right / pairs, 4) if pairs else None,
        "confident_errors": confident_wrong,
        "cases_with_a_gated_field": sum(bool(r.gated) for r in scored),
        "per_field": per_field,
        "records": [asdict(r) for r in records],
    }


async def record_all(
    cases: Sequence[ManifestCase], s: Settings, *, replay_only: bool = False
) -> list[CaseRecord]:
    """Cases one at a time: the model server is the bottleneck, and order keeps logs readable."""
    out: list[CaseRecord] = []
    for i, case in enumerate(cases, start=1):
        rec = await record_case(case, s, replay_only=replay_only)
        out.append(rec)
        log.info(
            "%d/%d %s %s: %d/6 right, gated %s (%.0f s)",
            i, len(cases), case.case_id, rec.status, len(rec.correct), rec.gated, rec.seconds,
        )  # fmt: skip
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m latch.evaluation.record")
    parser.add_argument("--tier", default="clean", choices=("clean", "scan", "photo"))
    parser.add_argument("--subset", default="ci", choices=("ci", "all"))
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--summary-only", action="store_true", help="replay only; never call the model"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")

    s = Settings()
    if not s.extraction.model_id:
        log.error("set LATCH_EXTRACTION__MODEL_ID (and __BASE_URL / __API_KEY for live calls)")
        return 2
    cases = select(
        load_manifest(Path(s.evaluation.manifest_path)),
        tier=args.tier,
        subset=args.subset,
        limit=args.limit,
    )
    records = asyncio.run(record_all(cases, s, replay_only=args.summary_only))
    summary = summarise(records, model_id=s.extraction.model_id)
    path = Path(s.extraction.cassette_dir) / SUMMARY_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    log.info(
        "%d cases, field accuracy %s, %s confident errors; summary in %s",
        summary["cases"], summary["field_accuracy"], summary["confident_errors"], path,
    )  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
