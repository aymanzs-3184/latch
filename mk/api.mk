# mk/api.mk — owned by the api folder.
.PHONY: test-api
test-api: ; $(PY) pytest -q latch/api $(PYTEST_ARGS)
.PHONY: api-openapi
api-openapi: ## regenerate latch/api/openapi.json
	$(PY) python -m latch.api.openapi
.PHONY: api-dev
api-dev: ## run the API on 127.0.0.1:8000 (reads .env; needs make dev-up + make migrate)
	$(PY) uvicorn latch.api.main:app --port 8000 $(API_ARGS)
