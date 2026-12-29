"""CLI for the rule generator — `docs/plans/rule_authoring.md` §5.

    python -m rulegen acquire  [--allow-disallowed] [--only <instrument_id> ...]
    python -m rulegen discover                         stages 3-4: targets + intervals
    python -m rulegen record                           route A via this session (writes cassettes)
    python -m rulegen extract  [--mode auto|api|session] [--samples N] [--rule R] [--interval I]
    python -m rulegen extract-b [--mode auto|live|replay] [--rule R] [--interval I]   route B
    python -m rulegen snapshot                         route C: dated guidance snapshots (network)
    python -m rulegen compile                          stage 6: pack + evidence + golden cases
    python -m rulegen verify                           stage 7: V1-V14 + reproducibility
    python -m rulegen independent                      out/independent_params.yaml (B + C only)
    python -m rulegen report                           rulegen/out/report.md + docs/LEGAL_REVIEW.md
    python -m rulegen all      [--mode ...] [--route-b ...]   everything but acquire/snapshot

`acquire` and `snapshot` touch the network; so do `extract` / `extract-b` when a key is set.
Everything else runs offline from `data/legal/raw`, the committed cassettes and the committed
snapshots, which is what makes a re-run byte-identical (V13). `compile`, `verify`, `report` and
`independent` all build the pack the same way `all` does (`Pipeline.from_cache`).
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import UTC, datetime

from rulegen.acquire import (
    FetchedVersion,
    Fetcher,
    RobotsDisallowed,
    acquire,
    discover,
    load_sources,
    write_sources_csv,
)
from rulegen.extract_a import Cassettes, build_client
from rulegen.extract_b import CassettesB, build_client_b
from rulegen.pipeline import OUT, ROOT, Pipeline
from rulegen.record_session import SESSION_SAMPLES, check_phrases, record
from rulegen.report import write_legal_review, write_report
from rulegen.secondary import load_secondary, snapshot
from rulegen.verify import CheckSet, summarise
from rulegen.verify.committed import verify_committed

SOURCES_YAML = ROOT / "rulegen" / "sources.yaml"
RAW_DIR = ROOT / "data" / "legal" / "raw"
SOURCES_CSV = ROOT / "latch" / "legal" / "data" / "sources.csv"
CASSETTE_DIR = ROOT / "rulegen" / "cassettes"
# Route A samples per interval when a real model answers (rule_authoring.md stage 5).
API_SAMPLES = 3

log = logging.getLogger("rulegen")


def cmd_acquire(args: argparse.Namespace) -> int:
    sources = load_sources(SOURCES_YAML)
    if args.only:
        sources = [s for s in sources if s.instrument_id in args.only]
        if not sources:
            log.error("no instrument in sources.yaml matches %s", args.only)
            return 2
    fetched: list[FetchedVersion] = []
    with Fetcher(allow_disallowed=args.allow_disallowed) as fetcher:
        for source in sources:
            try:
                links = discover(source, fetcher)
                fetched.extend(acquire(source, links, RAW_DIR, fetcher))
            except RobotsDisallowed as e:
                log.error(
                    "robots.txt forbids %s — rerun with --allow-disallowed only if the "
                    "team has recorded that decision in docs/DECISIONS.md",
                    e,
                )
                return 3
    write_sources_csv(fetched, SOURCES_CSV)
    new = sum(1 for f in fetched if f.downloaded)  # count, not any()
    log.info("%d versions on disk (%d newly downloaded); wrote %s", len(fetched), new, SOURCES_CSV)
    return 0


def cmd_discover(args: argparse.Namespace) -> int:
    pipeline = Pipeline.open()
    pipeline.discover()
    return 0


def cmd_record(args: argparse.Namespace) -> int:
    """Route A as a Claude Code session: write a cassette per interval from the readings."""
    pipeline = Pipeline.open()
    problems = check_phrases(pipeline.corpus)
    for problem in problems:
        log.error("%s", problem)
    if problems:
        log.error("a recorded reading describes text that is not in the corpus; nothing written")
        return 2
    pipeline.discover()
    cassettes = Cassettes(CASSETTE_DIR)
    total = 0
    for rule_id, spec in pipeline.specs.items():
        written = record(spec, pipeline.intervals[rule_id], pipeline.corpus, cassettes)
        total += len(written)
        log.info("%s: %d cassettes", rule_id, len(written))
    log.info("wrote %d cassettes to %s", total, CASSETTE_DIR)
    return 0


def cmd_extract(args: argparse.Namespace) -> int:
    pipeline = Pipeline.open()
    pipeline.discover()
    pipeline.narrow(rules=args.rule, intervals=args.interval)
    client = build_client(Cassettes(CASSETTE_DIR), mode=args.mode)
    pipeline.extract(client, samples=args.samples or _default_samples(client.model))
    return 0


def cmd_extract_b(args: argparse.Namespace) -> int:
    pipeline = Pipeline.open()
    pipeline.discover()
    pipeline.narrow(rules=args.rule, intervals=args.interval)
    pipeline.extract_b(build_client_b(CassettesB(), mode=args.mode))
    return 0


def _add_narrowing(p: argparse.ArgumentParser) -> None:
    """--rule / --interval: read only these (a targeted re-read; everything else untouched)."""
    p.add_argument("--rule", action="append", default=None, help="a rule id; repeatable")
    p.add_argument(
        "--interval", action="append", default=None, help="an interval id (rule@date); repeatable"
    )


def cmd_snapshot(args: argparse.Namespace) -> int:
    """Dated copies of the Tier-3 guidance pages, honouring each site's robots.txt."""
    now = datetime.now(tz=UTC)
    for source in load_secondary():
        result = snapshot(source, now=now)
        if isinstance(result, str):
            log.warning("%s", result)
        else:
            log.info("%s: snapshot %s (%s)", source.id, result.html_path.name, result.sha256[:12])
    return 0


def _from_cache() -> Pipeline | None:
    pipeline = Pipeline.open()
    pipeline.discover()
    pipeline.load_extractions()
    if not any(pipeline.extractions.values()):
        log.error("no extractions in %s; run `extract` or `record` first", OUT / "extract" / "a")
        return None
    pipeline.from_cache_after_discover()
    return pipeline


def cmd_compile(args: argparse.Namespace) -> int:
    pipeline = _from_cache()
    if pipeline is None:
        return 2
    log.info("wrote the pack to %s", pipeline.pack_dir)
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    if args.pack_only:
        return _report_checks(
            verify_committed(
                ROOT / "latch" / "rules" / "pack",
                ROOT / "latch" / "rules" / "tests" / "golden" / "generated",
                ROOT / "latch" / "legal" / "data" / "versions.json",
                evidence_root=ROOT,
            )
        )
    pipeline = _from_cache()
    if pipeline is None:
        return 2
    checks = pipeline.pack_checks
    checks.extend(pipeline.rerun_is_identical())
    checks.extend(pipeline.value_level_build_failures())
    return _report_checks(checks)


def cmd_independent(args: argparse.Namespace) -> int:
    pipeline = _from_cache()
    if pipeline is None:
        return 2
    log.info("wrote %s", pipeline.write_independent())
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    pipeline = _from_cache()
    if pipeline is None:
        return 2
    log.info("wrote %s", write_report(pipeline, OUT / "report.md"))
    log.info("wrote %s", write_legal_review(pipeline))
    return 0


def cmd_all(args: argparse.Namespace) -> int:
    pipeline = Pipeline.open()
    checks = pipeline.run_all(mode=args.mode, samples=args.samples, route_b_mode=args.route_b)
    log.info("wrote %s", write_report(pipeline, OUT / "report.md"))
    log.info("wrote %s", write_legal_review(pipeline))
    return _report_checks(checks)


def _default_samples(model: str) -> int:
    """One sample from a session recording, three from the API.

    `record_session` explains why a session reading is a single sample.
    """
    return SESSION_SAMPLES if model.startswith("claude-code-session:") else API_SAMPLES


def _report_checks(checks: CheckSet) -> int:
    """Log every pack-level verdict; a pack-level failure is a non-zero exit (§4)."""
    for result in checks.results:
        level = logging.ERROR if result.outcome == "failed" else logging.INFO
        log.log(level, "%s %s: %s", result.check, result.outcome, result.detail)
    failures = checks.pack_level_failures()
    if failures:
        log.error("%d pack-level check(s) failed; the pack is not usable", len(failures))
        return 1
    log.info("pack-level checks: %s", summarise(checks.results))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rulegen")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("acquire", help="fetch instrument versions (stage 1; the only online stage)")
    p.add_argument(
        "--allow-disallowed",
        action="store_true",
        help="download from hosts whose robots.txt forbids it (team decision)",
    )
    p.add_argument("--only", nargs="*", default=None, help="limit to these instrument ids")
    p.set_defaults(func=cmd_acquire)

    p = sub.add_parser("discover", help="stages 3-4: find each rule's sources, build intervals")
    p.set_defaults(func=cmd_discover)

    p = sub.add_parser("record", help="route A via this Claude Code session; writes cassettes")
    p.set_defaults(func=cmd_record)

    p = sub.add_parser("extract", help="stage 5: route A reads every interval")
    p.add_argument("--mode", choices=("auto", "api", "session"), default="auto")
    p.add_argument("--samples", type=int, default=None)
    _add_narrowing(p)
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("extract-b", help="route B: LangExtract on a non-Anthropic model")
    p.add_argument("--mode", choices=("auto", "live", "replay"), default="auto")
    _add_narrowing(p)
    p.set_defaults(func=cmd_extract_b)

    p = sub.add_parser("snapshot", help="route C: dated guidance snapshots (honours robots.txt)")
    p.set_defaults(func=cmd_snapshot)

    p = sub.add_parser("compile", help="stage 6: write the pack, its evidence and golden cases")
    p.set_defaults(func=cmd_compile)

    p = sub.add_parser("verify", help="stage 7: V1-V14 and reproducibility (V13)")
    p.add_argument(
        "--pack-only",
        action="store_true",
        help="check the committed pack with committed inputs only (CI: no legislation download)",
    )
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("independent", help="write out/independent_params.yaml (routes B + C)")
    p.set_defaults(func=cmd_independent)

    p = sub.add_parser("report", help="write rulegen/out/report.md and docs/LEGAL_REVIEW.md")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("all", help="discover, extract A+B, compile x2, verify, report")
    p.add_argument("--mode", choices=("auto", "api", "session"), default="auto")
    p.add_argument("--samples", type=int, default=None)
    p.add_argument("--route-b", choices=("auto", "live", "replay"), default="auto")
    p.set_defaults(func=cmd_all)

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s %(message)s",
    )
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
