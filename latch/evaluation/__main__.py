"""Offline evaluation command. Exit 0 means completed diagnostics, not a release pass."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from pydantic import ValidationError

from latch.config import Settings

from . import gate
from .harness import ClassifierMode, HarnessError, RequestedMode, Subset, evaluate
from .report import to_summary, write_report

logger = logging.getLogger(__name__)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode",
        choices=("auto", "replay", "stub"),
        default="auto",
        help="auto: strict replay with a model ID, otherwise explicit stub diagnostics",
    )
    parser.add_argument("--subset", choices=("all", "ci"), default="all")
    parser.add_argument("--classifier", choices=("keywords", "stub"), default="keywords")
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--corpus-out", type=Path)
    parser.add_argument("--cassette-dir", type=Path)
    parser.add_argument("--model-id")
    parser.add_argument("--out", type=Path, default=Path("eval_out"))
    parser.add_argument(
        "--tolerance-band-ids",
        type=Path,
        help="independently labelled JSON list of case IDs (optional)",
    )
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--gate", action="store_true", help="apply a reviewed policy and baseline")
    actions.add_argument(
        "--baseline-candidate",
        type=Path,
        help="prepare a new *.candidate.json for review from complete replay evidence",
    )
    parser.add_argument("--thresholds", type=Path, help="gate policy path (drafts always fail)")
    parser.add_argument("--baseline", type=Path, help="reviewed baseline path; never rewritten")
    parser.add_argument("--source-commit", help="full reviewed master SHA for a baseline candidate")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Write reports; exit 1 on case/gate failures, 2 on input/configuration errors.

    Standard environment/dotenv settings are read, but live/record settings are
    forced offline before any component factory is called. Without --gate, exit 0
    only says every selected pipeline case completed, not that quality passed.
    """
    parser = _parser()
    args = parser.parse_args(argv)
    if (args.thresholds is not None or args.baseline is not None) and not args.gate:
        parser.error("--thresholds/--baseline require --gate")
    if bool(args.baseline_candidate) != bool(args.source_commit):
        parser.error("--baseline-candidate and --source-commit must be supplied together")
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    try:
        settings = Settings()
        settings = settings.model_copy(
            update={
                "evaluation": settings.evaluation.model_copy(
                    update={
                        **({"manifest_path": args.manifest} if args.manifest is not None else {}),
                        **({"corpus_out": args.corpus_out} if args.corpus_out is not None else {}),
                    }
                ),
                "extraction": settings.extraction.model_copy(
                    update={
                        **({"model_id": args.model_id} if args.model_id is not None else {}),
                        **(
                            {"cassette_dir": args.cassette_dir}
                            if args.cassette_dir is not None
                            else {}
                        ),
                    }
                ),
            }
        )
        report = asyncio.run(
            evaluate(
                settings,
                mode=cast(RequestedMode, args.mode),
                subset=cast(Subset, args.subset),
                classifier_mode=cast(ClassifierMode, args.classifier),
                tolerance_band_path=args.tolerance_band_ids,
            )
        )
        write_report(report, args.out)
        sys.stdout.write(to_summary(report))
        exit_code = 1 if report.metrics.overall.errors else 0
        if args.gate:
            policy = gate.load_policy(args.thresholds or settings.evaluation.thresholds_path)
            path = args.baseline or settings.evaluation.baseline_path
            baseline = gate.load_baseline(path) if path.is_file() else None
            decision = gate.evaluate(report, policy, baseline)
            gate.write_result(decision, args.out)
            sys.stdout.write("\n" + gate.result_markdown(decision))
            exit_code = 0 if decision.passed else 1
        elif args.baseline_candidate:
            if not args.baseline_candidate.name.endswith(".candidate.json"):
                raise gate.GateConfigError("candidate_filename_required")
            candidate = gate.baseline_candidate(report, args.source_commit)
            args.baseline_candidate.parent.mkdir(parents=True, exist_ok=True)
            with args.baseline_candidate.open("x", encoding="utf-8") as stream:
                stream.write(candidate.model_dump_json(indent=2) + "\n")
            sys.stdout.write(
                "\nBaseline candidate prepared for review; active baseline unchanged.\n"
            )
    except HarnessError as exc:
        logger.error(json.dumps({"event": "evaluation_failed", "error": str(exc)}))
        return 2
    except gate.GateConfigError as exc:
        logger.error(json.dumps({"event": "evaluation_failed", "error": str(exc)}))
        return 2
    except (OSError, ValidationError):
        logger.error(
            json.dumps({"event": "evaluation_failed", "error": "configuration_or_output_error"})
        )
        return 2
    sys.stdout.write(
        "\nReports written: report.json and report.md in the selected output directory.\n"
    )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
