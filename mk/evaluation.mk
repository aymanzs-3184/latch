# mk/evaluation.mk — owned by the evaluation folder.
#
# `make eval` is an offline diagnostic over corpus/manifest.jsonl (latch/evaluation/README.md):
# replay extraction when LATCH_EXTRACTION__MODEL_ID is set, else the clearly-labelled stub.
# Dependencies come from the local uv cache only (--offline): nothing is downloaded mid-run.
EVAL_SUBSET ?= all
EVAL_OUT ?= eval_out/$(EVAL_SUBSET)
EVAL_ARGS ?=
EVAL_PY := LATCH_EXTRACTION__MODE=replay $(UV) run --locked --offline \
           --group extraction --group privacy --group evaluation python -X utf8

.PHONY: test-evaluation eval eval-full eval-gate eval-provenance eval-ci eval-sidecars
test-evaluation: ; $(PY) pytest -q latch/evaluation $(PYTEST_ARGS)

eval: ## evaluation harness, offline (EVAL_SUBSET=all|ci, EVAL_ARGS="--mode replay ...")
	$(EVAL_PY) -m latch.evaluation --subset $(EVAL_SUBSET) --out $(EVAL_OUT) $(EVAL_ARGS)

eval-full: ## explicitly every manifest record (all tiers)
	$(MAKE) eval EVAL_SUBSET=all

eval-gate: ## quality decision with the ACTIVE policy + reviewed baseline (fails while absent)
	$(EVAL_PY) -m latch.evaluation --subset $(EVAL_SUBSET) --out $(EVAL_OUT) --gate \
	  --thresholds latch/evaluation/thresholds.yaml --baseline latch/evaluation/baseline.json \
	  $(EVAL_ARGS)

eval-provenance: ## independent_params.yaml fingerprint matches the committed rule pack
	$(EVAL_PY) -m latch.evaluation.provenance check

# CI entry (latch/evaluation/ci/eval-gate.proposed.yml): any failing step stops it. No stub
# fallback, no baseline written, the committed answer key is never overwritten.
eval-ci: eval-provenance ## preflight, broken-rule controls, regenerate + compare, gated replay
	$(PY) pytest -q latch/evaluation/tests/test_gate_catches_broken_rule.py
	$(UV) run --locked --offline --group corpus --group extraction --group privacy \
	  python -X utf8 -m corpus.generate --out corpus/out \
	  --manifest corpus/out/ci-regenerated-manifest.jsonl
	$(EVAL_PY) -m latch.evaluation.provenance compare-manifests --generated corpus/out/ci-regenerated-manifest.jsonl
	$(MAKE) eval EVAL_SUBSET=ci EVAL_ARGS="--mode replay --gate \
	  --thresholds latch/evaluation/thresholds.yaml --baseline latch/evaluation/baseline.json"

eval-sidecars: ## OCR the scan/photo corpus tiers with the production text layer (needs tesseract)
	$(PY) python -m latch.evaluation.sidecars
