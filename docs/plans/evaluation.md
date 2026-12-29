# evaluation.md — `latch/evaluation/`

**The measurement system and the merge gate.** Runs the real components over the
labelled corpus in fixture-replay mode (no network, no cost), computes the metrics the
architecture commits to, and fails the build when safety regresses. Without this folder
the other three ML components have claims, not results.

Suggested bundle: D. Phase 1.

## Boundaries

- **You own:** `latch/evaluation/**` (incl. `fixtures/vlm/` cassettes),
  `latch/db/models/evaluation.py`, `latch/db/migrations/versions/evaluation/`,
  `latch/config/evaluation.py`, `mk/evaluation.mk`.
- **You read:** `latch.contracts`, every package's **public** factory/classes
  (`extraction`, `privacy`, `classifier`, `rules`), `latch.jobs.logic` (pure gate/timeline),
  `latch.classifier.metrics` (shared metric code), `corpus.schema` + `corpus/manifest.jsonl`.
- **You never touch:** other packages' code. If a component can't be driven from outside,
  write a request file.

## Files

```
latch/evaluation/
  __init__.py
  runner.py          run one case through the ports in-process (evaluation mode)
  harness.py         run the manifest → CaseResult list → metrics → report
  metrics.py         metric definitions + Wilson CIs + breakdowns
  gate.py            compare metrics to thresholds.yaml + baseline.json → pass/fail
  report.py          markdown + JSON output (CI job summary)
  thresholds.yaml    the gate (change = two approvals, it's a safety policy)
  baseline.json      metrics of main, committed; updated deliberately
  record.py          live mode: record VLM cassettes for the CI subset
  fixtures/vlm/      cassettes (committed)
  tests/
```

## Per-case runner (`runner.py`)

Same ports, same order as `jobs.pipeline`, no DB/queue. The two non-port decisions come
from `latch.jobs.logic` so production and evaluation cannot diverge.

```python
@dataclass(frozen=True)
class CaseResult:
    case: ManifestCase
    extraction: LeaseExtraction | None
    gated: list[FieldName]
    determination: Determination | None
    labels: list[ClauseLabel]
    error: str | None  # "not_a_lease", "unreadable_document", "cassette_missing", …
    timings_ms: dict[str, float]


async def run_case(case: ManifestCase, c: Components, s: Settings) -> CaseResult:
    data = (s.evaluation.corpus_out / case.document).read_bytes()
    doc = DocumentRef(
        document_id=uuid5(NS, case.case_id),
        case_id=NS_CASE,
        raw_key="",
        content_type=case.content_type,
        sha256=case.document_sha256,
    )
    rendered = await c.text_layer.read(doc, data)
    red = c.redactor.redact(rendered.pages)
    images = c.redactor.paint(rendered.page_images_png, red)
    x = await c.extractor.extract(doc, images, red.pages)
    gated = logic.gate_fields(x, s.extraction.confidence_threshold)
    # simulated student: types the TRUE value for every gated field
    x2 = x.with_answers({n: case.truth_fields[n] for n in gated})
    timeline = logic.build_timeline(x2, threshold, case.truth_timeline, assessment_date=FIXED_DATE)
    clauses = c.segmenter.segment(doc, red.pages)
    labels = c.classifier.classify(clauses)
    d = c.engine.determine(
        doc.document_id, x2.facts(threshold), timeline, labels, mode="evaluation"
    )
    return CaseResult(...)
```

- `FIXED_DATE` (e.g. 2026-09-01) keeps results reproducible across days.
- `mode="evaluation"` evaluates rules still `PENDING_LEGAL_REVIEW` (they are disabled in
  production). That is the only way to measure them before certification.
- Two scoring views: **assisted** (gated fields answered with truth — the product as
  used) and **unassisted** (what the model alone got right). Both are reported.

## Metrics (`metrics.py`) — exact definitions

Unit of analysis in brackets. All proportions carry a Wilson 95% interval.

| Metric | Definition | Target |
|---|---|---|
| **False-flag rate** [(case, rule)] | among pairs whose expected outcome ≠ `breach`, share where the engine output `BREACH` (assisted view) | **< 2%**, regression ≤ 0.5 pp |
| Recall on injected breaches [(case, rule)] | among pairs with expected `breach`, share where engine output `BREACH` | > 90% |
| Extraction accuracy [(case, field)] | unassisted: model value == truth, over non-occluded fields; reported for `rent_amount`, `bond_amount`, `agreement_date` (+ all six) | > 95% |
| **Confident-error rate** [(case, field)] | among fields that *passed* the gate (conf ≥ 0.85, source=model), share that are wrong. This is the number that measures whether the gate works. | < 1% |
| Abstention rate [case] | share of cases with ≥ 1 gated field | < 20% |
| Occlusion handling [(case, field)] | occluded fields that were gated (should be ~100%) | report |
| Rule-version accuracy [(case, rule)] | engine `rule_version` == manifest `expected_rules.rule_version` | 100% |
| Outcome confusion [(case, rule)] | 6×6 matrix expected vs actual | report |
| Clause REVIEW false-flag [clause] | synthetic corpus clauses gold `ok` flagged `review` | report (headline classifier numbers come from its hand-written test set) |
| Pipeline errors [case] | share of cases with `error` | report; `cassette_missing` > 0 fails |

Breakdowns: `tier × source × era`, and per rule. Headline table = all tiers pooled +
each tier separately (the architecture requires tiers be reported separately).

Tolerance-band cases (manifest bonds in `(cap, cap+tolerance]`) get their own line in the
report: they are the designed false-flag trap.

## Gate (`gate.py`, `thresholds.yaml`)

```yaml
version: 1
subset: ci                     # which manifest cases run in CI (ci_subset: true)
checks:
  false_flag_rate:        { max: 0.02, max_regression_pp: 0.5, scope: all_tiers }
  recall_injected:        { min: 0.90, scope: all_tiers }
  extraction_accuracy:    { min: 0.95, fields: [rent_amount, bond_amount, agreement_date], scope: [clean, scan] }
  confident_error_rate:   { max: 0.01, scope: all_tiers }
  abstention_rate:        { max: 0.20, scope: all_tiers }
  rule_version_accuracy:  { min: 1.0 }
  cassette_missing:       { max: 0 }
report_only: [photo_extraction_accuracy, classifier_review_false_flag, latency]
```

Gate rules:
- Compare the **point estimate** to the threshold (CIs are shown, not gated — small n would
  make CI-based gating flap).
- Regression is measured against `baseline.json` (committed metrics of `main`).
  `make eval-baseline` rewrites it; a PR that changes it must say why (CODEOWNERS: two approvals).
- Exit code 1 on any failed check; the markdown table goes to `$GITHUB_STEP_SUMMARY`.
- Which tiers gate extraction accuracy is a team decision — record it as a `D<n>` entry.

## Modes

```
make eval            # replay, CI subset, gate          (CI runs this on every PR)
make eval-full       # replay, every case with cassettes (nightly / before demos)
make eval-record     # LIVE: records cassettes for missing (case, sample) keys — costs money,
                     # needs LATCH_EXTRACTION__API_KEY, asks for confirmation with a cost estimate
make eval-baseline   # replay + write baseline.json
```

Replay components: `extraction.mode=replay`, `classifier.mode=onnx` (bundle fetched &
sha-checked; cached in CI), real `privacy`, real `rules` from the working tree.
A model-id change in `ExtractionSettings` misses every cassette → `cassette_missing` →
gate fails → someone must run `make eval-record` and review the numbers before merging.
That is the architecture's "refuse to ship vendor drift", mechanised.

## The gate must catch a broken rule (`tests/test_gate_catches_broken_rule.py`)

The architecture's acceptance test for this component:
1. Copy `latch/rules/pack/` to a tmp dir; set `tolerance: "-50.00"` in the bond rule
   (compliant bonds now "breach").
2. Run the harness on the CI subset with that pack.
3. Assert `gate.evaluate(...)` fails on `false_flag_rate`.
Second variant: swap `effective_from` of v2 to a year later → assert `rule_version_accuracy`
fails. Both run in CI (`@pytest.mark.slow`, but in the eval job).

## Output (`report.py`)

`eval_out/report.json` (all metrics + per-case rows) and `eval_out/report.md`:
headline table with CIs, per-tier table, per-rule confusion, tolerance-band line, list of
the 20 worst cases (case id, rule, expected, actual, gated fields) — no document text.
Optional: write `eval_runs`/`eval_cases` rows when `LATCH_EVAL_DB=1` for trend queries.

## Tests

- `test_metrics.py`: hand-built `CaseResult`s → exact metric values; Wilson CI known values.
- `test_gate.py`: thresholds + baseline → pass/fail matrix, regression arithmetic in pp.
- `test_runner.py`: with stub components and a 3-case fake manifest.
- `test_gate_catches_broken_rule.py` (above).
- `test_replay_only.py`: harness in replay mode with sockets disabled completes.

## Tasks

- **V1** `metrics.py` + tests (definitions exactly as the table).
- **V2** `runner.py` + `harness.py` with stubs and a fake manifest.
- **V3** `gate.py`, `thresholds.yaml`, `report.py` + tests.
- **V4** `record.py` (live, cost estimate + confirmation prompt) and the cassette layout.
- **V5** First real run: record the CI subset, commit cassettes, write `baseline.json`.
- **V6** Broken-rule tests; wire `make eval` into CI (see `github.md`).
- **V7** Model migration + optional DB persistence of runs.

## Done when

`make eval` runs offline in < 5 minutes on CI, prints the headline table, gates the PR,
and the broken-rule test proves the gate bites.
