# mk/core.mk — shared packages (contracts, config, db). Owned by bundle A.
.PHONY: test-contracts test-config test-db
test-contracts: ; $(PY) pytest -q latch/contracts $(PYTEST_ARGS)
test-config:    ; $(PY) pytest -q latch/config $(PYTEST_ARGS)
test-db:        ; $(PY) pytest -q latch/db $(PYTEST_ARGS)
