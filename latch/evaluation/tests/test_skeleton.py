"""Phase 0 placeholder so `make test-evaluation` has something to run. Replace in Phase 1."""

from latch.config import Settings


def test_settings_point_at_harness_paths():
    s = Settings()
    assert s.evaluation.thresholds_path.name == "thresholds.yaml"
    assert s.evaluation.manifest_path.name == "manifest.jsonl"
