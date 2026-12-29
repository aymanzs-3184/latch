"""Audit verified human data before fitting an evaluation baseline."""

import argparse
import importlib.metadata
import json
import logging
from pathlib import Path

from latch.contracts import ClauseCategory

from .baseline import fit_models, review_scores, save_baseline
from .dataset import audit, data_sha, load_records, prepare, write_records
from .metrics import bootstrap_ci, category_report, cohen_kappa, risk_report

log = logging.getLogger(__name__)


def main() -> int:
    """Produce one immutable run directory; no results before the data audit is ready."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    output: Path = args.out
    if output.exists():
        parser.error("output already exists; use a new run directory")
    try:
        data = prepare(load_records(args.input))
    except ValueError as error:
        log.error("annotation preparation failed: %s", error)
        return 2
    report = audit(data)
    if report["status"] != "ready":
        output.mkdir(parents=True)
        (output / "audit.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        log.error("baseline not trained: annotation audit needs human data")
        return 2
    try:
        fit = fit_models(data.train, data.val)
    except ValueError:
        log.error("baseline fit failed; check split support and the validation threshold")
        return 2
    output.mkdir(parents=True)
    for name in ("train", "val", "test"):
        write_records(output / f"{name}.jsonl", getattr(data, name))
    sha = save_baseline(
        output / "baseline.joblib", fit, data_sha([*data.train, *data.val, *data.test])
    )
    human = [
        r
        for r in [*data.train, *data.val, *data.test]
        if r.source != "synthetic"
        and r.human_verified
        and r.secondary_category is not None
        and r.secondary_risk is not None
    ]
    text = [r.text for r in data.test]
    gold = [r.category for r in data.test]
    predicted = [ClauseCategory(str(p)) for p in fit.category.predict(text)]
    metrics = {
        "audit": report,
        "data_sha256": data_sha([*data.train, *data.val, *data.test]),
        "artefact_sha256": sha,
        "category_C": fit.category_c,
        "risk_C": fit.risk_c,
        "threshold": fit.threshold,
        "sklearn_version": importlib.metadata.version("scikit-learn"),
        "val_category": fit.val_category,
        "val_risk": fit.val_risk,
        "test_category": category_report(gold, predicted),
        "test_category_ci95": bootstrap_ci(
            lambda y, p: category_report(y, p)["macro_f1"], gold, predicted
        ),
        "test_risk": risk_report(
            [r.risk for r in data.test], review_scores(fit.risk, text), fit.threshold
        ),
        "category_kappa": cohen_kappa(
            [r.category for r in human], [r.secondary_category for r in human]
        ),
        "risk_kappa": cohen_kappa([r.risk for r in human], [r.secondary_risk for r in human]),
    }
    (output / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    log.info("baseline evaluation run completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
