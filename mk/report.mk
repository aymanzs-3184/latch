# mk/report.mk — owned by the report folder.
.PHONY: test-report
test-report: ; $(PY) pytest -q latch/report $(PYTEST_ARGS)
