# mk/retrieval.mk — owned by the retrieval folder.
#
# `retrieval-index` and `retrieval-eval` need Postgres (make dev-up, make migrate) and the
# `retrieval` dependency group (sentence-transformers, rank-bm25); the model runs on a GPU when
# torch can use one (docs/notes/gpu-setup.md), else on the CPU.
.PHONY: test-retrieval retrieval-index retrieval-search retrieval-eval

test-retrieval: ; $(PY) pytest -q latch/retrieval $(PYTEST_ARGS)

retrieval-index: ## build/refresh legal_chunks from section_intervals (incremental)
	$(PY) python -m latch.retrieval index $(INDEX_ARGS)

retrieval-search: ## e.g. make retrieval-search Q="can my landlord keep the bond" ON=2024-03-01
	$(PY) python -m latch.retrieval search "$(Q)" --on $(ON)

retrieval-eval: ## recall@k / MRR + ablations over eval/queries.yaml -> eval/results.json
	$(PY) python -m latch.retrieval.eval.run_eval --check
