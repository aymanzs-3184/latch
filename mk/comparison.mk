# Optional comparison-only development commands; existing full-app targets are unchanged.
.PHONY: compare-prepare compare-dev test-comparison
compare-prepare: ## download and verify pinned public comparison model weights
	$(PY) --group extraction --group classifier python -m latch.comparison.prepare
compare-dev: ## run temporary comparison API on loopback port 8765
	$(PY) --group extraction --group classifier python -m latch.comparison
test-comparison: ## comparison tests (no DB or paid model API)
	$(PY) --group extraction --group classifier pytest -q latch/comparison/tests
