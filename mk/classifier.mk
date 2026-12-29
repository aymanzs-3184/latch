# mk/classifier.mk — owned by the classifier folder.
.PHONY: test-classifier classifier-prepare classifier-baseline classifier-annotate classifier-export
test-classifier: ; $(PY) pytest -q latch/classifier $(PYTEST_ARGS)
classifier-prepare: ; $(PY) -m latch.classifier.prepare --input "$(INPUT)" --out "$(OUT)"
classifier-baseline: ; $(PY) -m latch.classifier.train_baseline --input "$(INPUT)" --out "$(OUT)"
classifier-annotate: ; $(PY) -m latch.classifier.annotate --input "$(INPUT)" --out "$(OUT)" --author "$(AUTHOR)"
classifier-export: ; $(PY) -m latch.classifier.export --artefact "$(INPUT)" --sha256 "$(SHA256)" --validation "$(VALIDATION)" --out "$(OUT)"
