# mk/corpus.mk — owned by the corpus folder.
.PHONY: test-corpus corpus corpus-templates corpus-forms
test-corpus: ; $(PY) pytest -q corpus $(PYTEST_ARGS)
corpus: ## regenerate corpus/out + manifest.jsonl (120 leases x clean/scan/photo, seed 7)
	$(PY) python -m corpus.generate
corpus-templates: ## rebuild corpus/templates/*.docx from data/legal/raw (prescribed forms)
	$(PY) python -m corpus.forms
corpus-forms: corpus-templates ## the same leases on the prescribed forms -> manifest_forms.jsonl (LibreOffice)
	$(PY) python -m corpus.generate --forms
