# mk/rules.mk — owned by the rules folder.
.PHONY: test-rules
test-rules: ; $(PY) pytest -q latch/rules $(PYTEST_ARGS)

.PHONY: rules-worklist
rules-worklist:  ## markdown list of pending legal values (PACK=dir to override)
	@$(PY) python -m latch.rules.worklist $(PACK)
