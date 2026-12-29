"""The pipeline `python -m rulegen all` runs, as one function per stage.

    sources.yaml -> 1 ACQUIRE -> 2 PARSE -> 3 DISCOVER -> 4 INTERVALS -> 5 EXTRACT
                 -> 6 COMPILE -> 7 VERIFY -> pack/*.yaml + evidence/*.json + report.md

Stages 3-7 live here; stage 1 is `acquire.py` (network, run on its own) and stage 2 is
`corpus.py` (lazy, cached). Every stage is a plain function over plain data, so each one can be
run and inspected alone — which is how the whole thing stays debuggable.
"""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from rulegen import certify, independent, resolutions
from rulegen import compile as compile_mod
from rulegen.corpus import Corpus, principal_acts, regulation_ids
from rulegen.discover import RuleTargetSpec, Snapshot, discover_rule, load_targets, write_snapshots
from rulegen.extract_a import (
    Cassettes,
    Client,
    ExtractionError,
    MissingCassette,
    build_client,
    company,
    extract_interval,
    models_of,
    read_results,
    write_result,
)
from rulegen.extract_b import (
    CassettesB,
    ClientB,
    RouteBError,
    build_client_b,
    extract_interval_b,
    write_reading,
)
from rulegen.intervals import Interval, build_intervals
from rulegen.record_session import SESSION_SAMPLES
from rulegen.schema import RouteResult
from rulegen.secondary import SecondaryReading, load_secondary, read_current
from rulegen.verify import CheckResult, CheckSet, dates, entailment, formal, golden, mutate, repro

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
TARGETS = ROOT / "rulegen" / "targets.yaml"
SOURCES = ROOT / "rulegen" / "sources.yaml"
OUT = ROOT / "rulegen" / "out"


@dataclass
class Pipeline:
    """Shared state for one run: the corpus, the targets, and where everything goes."""

    corpus: Corpus
    specs: Mapping[str, RuleTargetSpec]
    regulations: Sequence[str]
    acts: Mapping[str, str]
    out: Path = OUT
    pack_dir: Path = compile_mod.PACK_DIR
    evidence_dir: Path = compile_mod.EVIDENCE_DIR
    golden_dir: Path = compile_mod.GOLDEN_DIR

    snapshots: dict[str, list[Snapshot]] = field(default_factory=dict)
    intervals: dict[str, list[Interval]] = field(default_factory=dict)
    extractions: dict[str, dict[str, RouteResult]] = field(default_factory=dict)
    versions: dict[str, list[compile_mod.RuleVersion]] = field(default_factory=dict)
    pack_checks: CheckSet = field(default_factory=CheckSet)
    # route B per rule per interval: the result, or a sentence saying why there is none
    route_b: dict[str, dict[str, RouteResult | str]] = field(default_factory=dict)
    route_b_model: str = "none"
    route_c: dict[str, list[SecondaryReading]] = field(default_factory=dict)
    feedback: compile_mod.PackFeedback | None = None
    judge: entailment.Judge = field(default_factory=lambda: entailment.CassetteJudge(None))

    @classmethod
    def open(cls, *, root: Path = ROOT, out: Path = OUT) -> Pipeline:
        return cls(
            corpus=Corpus.open(root=root),
            specs=load_targets(root / "rulegen" / "targets.yaml"),
            regulations=regulation_ids(root / "rulegen" / "sources.yaml"),
            acts=principal_acts(root / "rulegen" / "sources.yaml"),
            out=out,
        )

    # ---- stage 3 + 4 -------------------------------------------------------------

    def discover(self) -> None:
        """Every rule's source set at every commencement date, then collapsed into intervals."""
        grid = self.corpus.commencement_dates()
        log.info("discovery grid: %d commencement dates, %s to %s", len(grid), grid[0], grid[-1])
        for rule_id, spec in self.specs.items():
            snaps = discover_rule(
                spec,
                self.corpus,
                grid=grid,
                regulation_ids=self.regulations,
                principal_acts=self.acts,
            )
            write_snapshots(rule_id, snaps, self.out / "targets")
            ivs = build_intervals(snaps, self.corpus, seed_instruments=spec.seed_instruments)
            self.snapshots[rule_id] = snaps
            self.intervals[rule_id] = ivs
            live = [i for i in ivs if not i.no_source]
            log.info(
                "%s: %d snapshots -> %d intervals (%d with a source)",
                rule_id,
                len(snaps),
                len(ivs),
                len(live),
            )

    def narrow(
        self, *, rules: Sequence[str] | None = None, intervals: Sequence[str] | None = None
    ) -> None:
        """Keep only these rules / interval ids (after `discover`), for a targeted re-read.

        Only `extract` / `extract-b` use it: a compile from a narrowed pipeline would describe
        part of the law, so `all`, `compile` and `verify` never narrow.
        """
        if rules:
            unknown = sorted(set(rules) - set(self.specs))
            if unknown:
                raise ValueError(f"unknown rule id(s): {unknown}")
            self.specs = {r: s for r, s in self.specs.items() if r in rules}
        if intervals:
            known = {i.interval_id for ivs in self.intervals.values() for i in ivs}
            unknown = sorted(set(intervals) - known)
            if unknown:
                raise ValueError(f"unknown interval id(s): {unknown}")
            self.intervals = {
                r: [i for i in ivs if i.interval_id in intervals]
                for r, ivs in self.intervals.items()
            }

    # ---- stage 5 -----------------------------------------------------------------

    def extract(self, client: Client, *, samples: int) -> None:
        """Ask route A to read every interval that has a source."""
        for rule_id, spec in self.specs.items():
            results: dict[str, RouteResult] = {}
            if spec.parameterless:  # nothing to read: compile builds it from discovery alone
                self.extractions[rule_id] = results
                continue
            for interval in self.intervals[rule_id]:
                if interval.no_source:
                    continue
                try:
                    result = extract_interval(spec, interval, self.corpus, client, samples=samples)
                except MissingCassette as e:
                    log.error("%s", e)
                    raise
                results[interval.interval_id] = result
                write_result(result, self.out / "extract" / "a")
            self.extractions[rule_id] = results
            log.info("%s: %d intervals read by %s", rule_id, len(results), client.model)

    def extract_b(self, client: ClientB) -> None:
        """Route B reads every interval with a source. A missing reading is recorded, not
        fatal: V5 then says `inconclusive` and why."""
        self.route_b_model = client.model
        for rule_id, spec in self.specs.items():
            results: dict[str, RouteResult | str] = {}
            if spec.parameterless:
                self.route_b[rule_id] = results
                continue
            for interval in self.intervals[rule_id]:
                if interval.no_source:
                    continue
                try:
                    result, reading = extract_interval_b(spec, interval, self.corpus, client)
                except RouteBError as e:
                    results[interval.interval_id] = str(e)
                    continue
                results[interval.interval_id] = result
                write_reading(rule_id, interval.interval_id, reading, self.out / "extract" / "b")
            self.route_b[rule_id] = results
            got = sum(isinstance(r, RouteResult) for r in results.values())
            log.info(
                "%s: route B read %d/%d intervals (%s)", rule_id, got, len(results), client.model
            )

    def read_secondary(self, client: ClientB) -> None:
        """Route C: the guidance snapshots, read for the current interval of each rule."""
        sources = load_secondary()
        for rule_id, spec in self.specs.items():
            self.route_c[rule_id] = (
                [] if spec.parameterless else read_current(spec, sources, client)
            )

    def write_independent(self) -> Path:
        """`out/independent_params.yaml`, from routes B and C only."""
        parameterless = {
            rule_id: [(v.effective_from, v.effective_to) for v in self.versions.get(rule_id, [])]
            for rule_id, spec in self.specs.items()
            if spec.parameterless
        }
        rules, missing = independent.build(
            self.intervals, self.route_b, self.route_c, parameterless=parameterless
        )
        return independent.write(
            rules,
            missing,
            route_b_model=self.route_b_model,
            pack_dir=self.pack_dir,
            path=self.out / "independent_params.yaml",
        )

    def load_extractions(self) -> None:
        """Re-use what is already in `out/extract/a/` — for `verify` without re-extracting."""
        for rule_id in self.specs:
            self.extractions[rule_id] = read_results(self.out / "extract" / "a", rule_id)

    # ---- stage 6 -----------------------------------------------------------------

    def compile_pack(self) -> list[Path]:
        """Merge, status, and write every rule file plus its evidence."""
        env = compile_mod.environment()
        signoffs = certify.load()
        written: list[Path] = []
        for rule_id, spec in self.specs.items():
            versions = compile_mod.build_versions(
                spec,
                self.intervals[rule_id],
                self.extractions.get(rule_id, {}),
                self.corpus,
                route_b=self.route_b.get(rule_id),
                route_c=self.route_c.get(rule_id, ()),
                judge=self.judge,
                feedback=self.feedback,
            )
            versions = [_with_signoff(v, signoffs) for v in versions]
            self.versions[rule_id] = versions
            for version in versions:
                yaml_path, _evidence, enabled, reasons = compile_mod.write_version(
                    version, pack_dir=self.pack_dir, evidence_dir=self.evidence_dir, env=env
                )
                written.append(yaml_path)
                log.info(
                    "%s v%d  %s..%s  %s%s",
                    rule_id,
                    version.version,
                    version.effective_from,
                    version.effective_to or "open",
                    "ENABLED" if enabled else "disabled",
                    "" if enabled else f" ({reasons[0]})",
                )
        return written

    def prune_pack(self, written: Sequence[Path]) -> list[Path]:
        """Delete rule files this run did not write.

        Without this, shrinking a rule from three versions to two leaves v3 behind, the loader
        reads it, and the pack describes law that the generator no longer believes in.
        """
        keep = {p.name for p in written}
        removed = []
        for path in sorted(self.pack_dir.glob("*.yaml")):
            if path.name not in keep:
                path.unlink()
                removed.append(path)
                log.warning("removed stale rule file %s", path.name)
        return removed

    # ---- stage 7 -----------------------------------------------------------------

    def verify_pack(self) -> CheckSet:
        """The pack-level checks: V1, V11, V12, V13, V14, plus V8's revocation claims.

        Also leaves V12 (per rule) and V14 (per version) in `self.feedback` for pass 2.
        """
        checks = CheckSet()
        checks.extend(dates.check_revocations(self.corpus, SOURCES))

        before = repro.fingerprint(self.pack_dir)
        v1, pack = formal.check_loads(self.pack_dir, evidence_root=ROOT)
        checks.extend(v1)
        if pack is None:
            self.pack_checks = checks
            return checks

        v11 = formal.check_properties(pack)
        checks.extend(v11)

        # Keyed by plain `str`: Mapping is invariant in its key type, so a dict[RuleId, ...]
        # is not a Mapping[str, ...] however much RuleId is a str underneath.
        cases = {str(rid): golden.generate(pack, rid) for rid in sorted(pack.rules)}
        golden.write(cases, self.golden_dir)
        v12 = golden.check(pack, cases)
        checks.extend(v12)

        # V14: every mutation of every value and date must be caught by some check.
        v14 = mutate.run(self.pack_dir, cases, self.known_dates(), evidence_root=ROOT)
        for results in v14.values():
            checks.extend(results)
        v1_stable = CheckResult(
            "V1",
            formal.V1_NAME,
            "passed" if all(r.ok for r in v1) else "failed",
            "the pack loads with env=prod (schema, expressions, versions, evidence shas)",
        )
        self.feedback = compile_mod.PackFeedback(
            v12={rule_id: [r] for rule_id, r in zip(sorted(cases), v12, strict=True)},
            v14=v14,
            pack_wide={
                rule_id: [v1_stable, *(r for r in v11 if r.detail.startswith(rule_id))]
                for rule_id in sorted(cases)
            },
        )

        # V13: the pack files must not have moved while we were checking them, and a second
        # render must reproduce them exactly.
        after = repro.fingerprint(self.pack_dir)
        checks.extend(repro.check(before, after))
        self.pack_checks = checks
        return checks

    def known_dates(self) -> set[date]:
        """Dates a pack may use: every commencement, plus each displaced-period bound the law
        states in words (rulegen/resolutions.py). A mutated date is in neither, so V8 still
        catches it."""
        known = set(self.corpus.commencement_dates())
        for spec in self.specs.values():
            known |= set(resolutions.grounded_dates(spec.resolutions.windows))
        return known

    def rerun_is_identical(self) -> list[CheckResult]:
        """V13 proper: render everything a second time and compare the bytes."""
        before = repro.fingerprint(self.pack_dir)
        golden_before = repro.fingerprint(self.golden_dir)
        self.compile_pack()
        env_pack = repro.fingerprint(self.pack_dir)
        out = repro.check(before, env_pack, what="pack")
        pack_ok = all(r.ok for r in out)
        if pack_ok:
            # Golden files are regenerated by verify_pack, so re-check them too.
            _v1, pack = formal.check_loads(self.pack_dir, evidence_root=ROOT)
            if pack is not None:
                cases = {str(rid): golden.generate(pack, rid) for rid in sorted(pack.rules)}
                golden.write(cases, self.golden_dir)
                out.extend(
                    repro.check(
                        golden_before, repro.fingerprint(self.golden_dir), what="golden cases"
                    )
                )
        return out

    # ---- the whole thing ---------------------------------------------------------

    @staticmethod
    def _refuse_same_company(a_model: str, b_model: str, where: str) -> None:
        """V5 compares two readers; one company reading twice is not a second opinion."""
        if company(a_model) == company(b_model):
            raise ExtractionError(
                f"route A ({a_model}) and route B ({b_model}) share a company "
                f"({company(a_model)}) for {where}; run route B from its cassettes "
                "(--route-b replay) or another key"
            )

    def run_all(
        self, *, mode: str = "auto", samples: int | None = None, route_b_mode: str = "auto"
    ) -> CheckSet:
        """`python -m rulegen all`."""
        cassettes = Cassettes(ROOT / "rulegen" / "cassettes")
        client = build_client(cassettes, mode=mode)
        n = samples if samples is not None else _samples_for(client)
        client_b = build_client_b(CassettesB(), mode=route_b_mode)
        a_models, b_models = models_of(client), getattr(client_b, "models", (client_b.model,))
        if len(a_models) == 1 and len(b_models) == 1:
            # One model each side (a live run): refuse before paying for anything.
            self._refuse_same_company(a_models[0], b_models[0], "every interval")
        self.judge = entailment.default_judge()
        self.discover()
        self.extract(client, samples=n)
        self.extract_b(client_b)
        # Replay lists several models per route (rules recorded at different times, D32), so the
        # check is per interval: the two readings of one interval must come from two companies.
        for rule_id, readings in self.extractions.items():
            for interval_id, a in readings.items():
                b = self.route_b.get(rule_id, {}).get(interval_id)
                if isinstance(b, RouteResult):
                    self._refuse_same_company(a.model, b.model, interval_id)
        self.read_secondary(client_b)
        checks = self.compile_two_pass()
        checks.extend(self.rerun_is_identical())
        checks.extend(self.value_level_build_failures())
        self.write_independent()
        self.pack_checks = checks
        return checks

    def compile_two_pass(self) -> CheckSet:
        """Pass 1 (value-level checks only; V12/V14 not run, so nothing can be enabled), the
        pack-level checks, pass 2 (V12/V14 folded in), and the pack-level checks again on the
        final pack. Returns the final pack-level results."""
        self.feedback = None
        self.prune_pack(self.compile_pack())
        self.verify_pack()
        self.prune_pack(self.compile_pack())
        return self.verify_pack()

    def from_cache(self) -> CheckSet:
        """Everything `all` does except calling a model: route A and B from their cassettes /
        `out/extract`, route C from committed snapshots. Gives the same pack as `all`."""
        self.discover()
        self.load_extractions()
        return self.from_cache_after_discover()

    def from_cache_after_discover(self) -> CheckSet:
        """`from_cache` for a pipeline that has already discovered and loaded route A."""
        client_b = build_client_b(CassettesB(), mode="replay")
        self.judge = entailment.default_judge()
        self.extract_b(client_b)
        self.read_secondary(client_b)
        self.pack_checks = self.compile_two_pass()
        return self.pack_checks

    def value_level_build_failures(self) -> list[CheckResult]:
        """Per-value checks whose failure §4 says fails the build (V7: a second text copy
        disagrees with our parse). Surfaced at pack level so the exit code reflects them."""
        return [
            r
            for versions in self.versions.values()
            for v in versions
            for r in v.checks.failures()
            if r.check == "V7"
        ]


def _samples_for(client: Client) -> int:
    """Three samples from the API; one from a session recording (see `record_session`)."""
    return SESSION_SAMPLES if client.model.startswith("claude-code-session:") else 3


__all__ = ["Pipeline"]


def _with_signoff(
    version: compile_mod.RuleVersion, signoffs: Sequence[certify.Certification]
) -> compile_mod.RuleVersion:
    """Attach a person's sign-off (D19) when one confirmed exactly these values."""
    values = {p.name: p.value for p in version.extraction.params if p.value is not None}
    cert = certify.find(signoffs, version.rule_id, version.effective_from, values)
    return dataclasses.replace(version, certification=cert) if cert else version
