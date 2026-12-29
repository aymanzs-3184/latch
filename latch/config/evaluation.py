"""Evaluation harness settings. Owner: evaluation."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict


class EvaluationSettings(BaseModel):
    model_config = ConfigDict(frozen=True)
    thresholds_path: Path = Path("latch/evaluation/thresholds.yaml")
    baseline_path: Path = Path("latch/evaluation/baseline.json")
    manifest_path: Path = Path("corpus/manifest.jsonl")
    corpus_out: Path = Path("corpus/out")
    organic_dir: Path = Path("data/organic")  # gitignored, real leases with consent
