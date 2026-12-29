# mk/legal.mk — owned by the legal folder.
.PHONY: test-legal legal-ingest legal-derive legal-verify legal-changed legal-worklist legal-snapshot legal-export
test-legal: ; $(PY) pytest -q latch/legal $(PYTEST_ARGS)
legal-ingest:   ## load act_versions + act_sections from data/legal/raw
	$(PY) python -m latch.legal ingest --offline $(ARGS)
legal-derive:   ## recompute section_intervals
	$(PY) python -m latch.legal derive
legal-verify:   ## check versions.json, the files and the database
	$(PY) python -m latch.legal verify
legal-changed:  ## make legal-changed VERSION=111
	$(PY) python -m latch.legal changed --version $(VERSION)
legal-worklist: ## regenerate the block in docs/LEGAL_REVIEW.md
	$(PY) python -m latch.legal worklist
legal-snapshot: ## make legal-snapshot SECTIONS=3,31,40,44,405,406,539 [OFFLINE=1]
	$(PY) python -m latch.legal snapshot --sections $(SECTIONS) $(if $(OFFLINE),--offline)
legal-export:   ## write sections as JSONL for rulegen
	$(PY) python -m latch.legal export
