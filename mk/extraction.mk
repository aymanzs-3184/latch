# mk/extraction.mk — owned by the extraction folder.
.PHONY: test-extraction
test-extraction: ; $(PY) pytest -q latch/extraction $(PYTEST_ARGS)
.PHONY: score-segments
# GOLD=<jsonl with document + clauses[].text>, ROOT=<folder with the documents>
score-segments: ; $(PY) python -m latch.extraction.score_segments $(or $(GOLD),corpus/manifest.jsonl) --root $(or $(ROOT),corpus/out)
