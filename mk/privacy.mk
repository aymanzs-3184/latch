# mk/privacy.mk — owned by the privacy folder.
.PHONY: test-privacy
test-privacy: ; $(PY) pytest -q latch/privacy $(PYTEST_ARGS)
