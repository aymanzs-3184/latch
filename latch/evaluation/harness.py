"""Batch evaluation using local documents and offline component factories only."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from corpus.schema import ManifestCase
from latch import classifier, extraction, privacy, rules
from latch.config import Settings

from .report import EvaluationReport, RunMetadata, build_report
from .runner import ASSESSMENT_DATE, CaseResult, Components, run_case

RequestedMode = Literal["auto", "stub", "replay"]
OfflineMode = Literal["stub", "replay"]
Subset = Literal["all", "ci"]
ClassifierMode = Literal["keywords", "stub"]


class HarnessError(Exception):
    """Safe configuration/input error code; never an underlying exception message."""


@dataclass(frozen=True, slots=True)
class Manifest:
    cases: tuple[ManifestCase, ...]
    sha256: str


def load_manifest(path: Path) -> Manifest:
    """Validate the complete UTF-8 JSONL answer key, rejecting empty/duplicate cases."""
    try:
        data = path.read_bytes()
        lines = data.decode("utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        raise HarnessError("manifest_unreadable") from exc
    cases: list[ManifestCase] = []
    seen: set[str] = set()
    for line in lines:
        if not line.strip():
            continue
        try:
            case = ManifestCase.model_validate_json(line)
        except ValidationError as exc:
            raise HarnessError("manifest_invalid") from exc
        if case.case_id in seen:
            raise HarnessError("manifest_duplicate_case_id")
        seen.add(case.case_id)
        cases.append(case)
    if not cases:
        raise HarnessError("manifest_empty")
    # A baseline must survive a checkout changing LF to CRLF on Windows.
    return Manifest(tuple(cases), hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest())


def select_cases(cases: Sequence[ManifestCase], subset: Subset) -> tuple[ManifestCase, ...]:
    """Select all records (default) or the explicitly labelled CI subset."""
    if subset not in {"all", "ci"}:
        raise HarnessError("subset_invalid")
    selected = tuple(c for c in cases if subset == "all" or c.ci_subset)
    if not selected:
        raise HarnessError("selected_subset_empty")
    return selected


def _tolerance_ids(
    path: Path | None, manifest: Manifest, subset: Sequence[ManifestCase]
) -> set[str] | None:
    if path is None:
        return None
    try:
        value: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise HarnessError("tolerance_labels_unreadable") from exc
    if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
        raise HarnessError("tolerance_labels_invalid")
    ids = set(value)
    if len(ids) != len(value) or not ids.issubset(c.case_id for c in manifest.cases):
        raise HarnessError("tolerance_labels_invalid")
    return ids.intersection(c.case_id for c in subset)


def offline_settings(
    settings: Settings, requested: RequestedMode, classifier_mode: ClassifierMode
) -> tuple[
    Settings, OfflineMode, Literal["explicit_stub", "model_id_not_configured", "configured_replay"]
]:
    """Force replay/stub factories even if incoming environment settings request live I/O.

    Auto uses strict replay whenever a model ID is configured. Without an ID it is
    an explicitly labelled bootstrap diagnostic, not a model evaluation. There is
    no retry/fallback from replay to stub after a missing cassette or model change.
    """
    if requested not in {"auto", "stub", "replay"}:
        raise HarnessError("mode_invalid")
    if classifier_mode not in {"keywords", "stub"}:
        raise HarnessError("classifier_mode_invalid")
    x = settings.extraction
    if not 0 <= x.confidence_threshold <= 1 or x.samples < 1 or not math.isfinite(x.temperature):
        raise HarnessError("extraction_settings_invalid")
    model_id = x.model_id.strip()
    if requested == "replay" and not model_id:
        raise HarnessError("replay_requires_model_id")
    mode: OfflineMode = "stub" if requested == "stub" or not model_id else "replay"
    reason: Literal["explicit_stub", "model_id_not_configured", "configured_replay"] = (
        "explicit_stub"
        if requested == "stub"
        else "model_id_not_configured"
        if mode == "stub"
        else "configured_replay"
    )
    # Reader/segmenter must be real even for the bootstrap stub extractor. The
    # extractor's own factory receives a separate copy with its effective mode.
    safe = settings.model_copy(
        update={
            "core": settings.core.model_copy(update={"env": "test"}),
            "extraction": x.model_copy(
                update={"mode": "replay", "api_key": None, "model_id": model_id}
            ),
            "classifier": settings.classifier.model_copy(
                update={"mode": classifier_mode, "llm_api_key": None, "llm_offline": True}
            ),
            "rules": settings.rules.model_copy(update={"mode": "real"}),
        }
    )
    return safe, mode, reason


def build_components(settings: Settings, extraction_mode: OfflineMode) -> Components:
    """Build just the six offline ports; no worker wiring, database or object store."""
    if settings.extraction.mode != "replay" or extraction_mode not in {"stub", "replay"}:
        raise HarnessError("offline_settings_required")
    if settings.classifier.mode not in {"keywords", "stub"} or settings.rules.mode != "real":
        raise HarnessError("offline_settings_required")
    extractor_settings = settings.model_copy(
        update={"extraction": settings.extraction.model_copy(update={"mode": extraction_mode})}
    )
    try:
        return Components(
            text_layer=extraction.build_text_layer(settings),
            redactor=privacy.build_redactor(settings),
            extractor=extraction.build_extractor(extractor_settings),
            segmenter=extraction.build_segmenter(settings),
            classifier=classifier.build_classifier(settings),
            engine=rules.build_engine(settings),
        )
    except Exception as exc:
        raise HarnessError("components_unavailable") from exc


async def run_cases(
    cases: Sequence[ManifestCase], components: Components, settings: Settings
) -> tuple[CaseResult, ...]:
    """Run sequentially; case failures are retained and do not drop later records.

    Injected ports must be offline. Cancellation propagates through run_case.
    Reports score elapsed stage timings in milliseconds, not seconds.
    """
    return tuple([await run_case(case, components, settings) for case in cases])


async def evaluate(
    settings: Settings,
    *,
    mode: RequestedMode = "auto",
    subset: Subset = "all",
    classifier_mode: ClassifierMode = "keywords",
    tolerance_band_path: Path | None = None,
) -> EvaluationReport:
    """Run the selected manifest offline and return a diagnostic report (no quality gate).

    No documents are generated, answer keys overwritten, live calls made or database
    connections opened. Report paths/writes belong to the caller. Stub results are
    always declared; absent replay recordings remain per-case cassette_missing.
    """
    manifest = load_manifest(settings.evaluation.manifest_path)
    cases = select_cases(manifest.cases, subset)
    tolerance_ids = _tolerance_ids(tolerance_band_path, manifest, cases)
    safe, effective_mode, reason = offline_settings(settings, mode, classifier_mode)
    components = build_components(safe, effective_mode)
    results = await run_cases(cases, components, safe)
    stubs = tuple(
        name
        for name in ("text_layer", "redactor", "extractor", "segmenter", "classifier", "engine")
        if getattr(getattr(components, name), "IS_STUB", False)
    )
    determinations = [r.determination for r in results if r.determination is not None]
    return build_report(
        results,
        extraction_mode=effective_mode,
        stub_components=stubs,
        confidence_threshold=safe.extraction.confidence_threshold,
        tolerance_band_case_ids=tolerance_ids,
        run=RunMetadata(
            manifest_sha256=manifest.sha256,
            subset=subset,
            mode_reason=reason,
            extractor_model_id="stub" if effective_mode == "stub" else safe.extraction.model_id,
            prompt_version=safe.extraction.prompt_version,
            samples=safe.extraction.samples,
            temperature=safe.extraction.temperature,
            classifier_mode=classifier_mode,
            assessment_date=ASSESSMENT_DATE.isoformat(),
            redact_addresses=safe.privacy.redact_addresses,
            rule_pack_shas=tuple(sorted({d.rule_pack_sha for d in determinations})),
            engine_versions=tuple(sorted({d.engine_version for d in determinations})),
        ),
    )
