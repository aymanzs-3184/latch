# mk/jobs.mk — owned by the jobs folder.
.PHONY: test-jobs
test-jobs: ; $(PY) pytest -q latch/jobs $(PYTEST_ARGS)
.PHONY: worker
worker: ## run the job worker (reads .env; one process works LATCH_JOBS__CONCURRENCY jobs)
	$(PY) python -m latch.jobs
