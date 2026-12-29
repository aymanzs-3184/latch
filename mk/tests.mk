# mk/tests.mk — owned by the tests folder (shared with .gitlab-ci.yml).
.PHONY: test-architecture test-integration migrations-check
test-architecture: ; $(PY) pytest -q tests/architecture $(PYTEST_ARGS)
test-integration:  ; $(PY) pytest -q tests/integration -m "db" $(PYTEST_ARGS)
migrations-check:  ## upgrade heads -> check -> downgrade base -> upgrade heads
	$(PY) alembic upgrade heads && $(PY) alembic check && \
	$(PY) alembic downgrade base && $(PY) alembic upgrade heads

# Every CI job the shell runner can't run (D20/D22), in CI's order, against `make dev-up`:
# types, db, migrations, integration, web, web-e2e. `make ci-local SKIP_E2E=1` leaves out
# Playwright. On Windows, if Playwright's bundled Chromium is missing, use the installed Edge:
# `make ci-local PLAYWRIGHT_CHANNEL=msedge`.
.PHONY: ci-local
ci-local: ## run every container-backed CI job locally (starts make dev-up)
	$(MAKE) dev-up
	$(MAKE) types
	$(PY) pytest -q -m "db and not slow"
	$(MAKE) migrations-check
	$(MAKE) test-integration
	cd web && export NEXT_TELEMETRY_DISABLED=1 && pnpm install --frozen-lockfile && \
	  pnpm typecheck && pnpm lint && pnpm test && pnpm build
ifneq ($(SKIP_E2E),1)
	cd web && NEXT_TELEMETRY_DISABLED=1 PLAYWRIGHT_CHANNEL=$(PLAYWRIGHT_CHANNEL) pnpm e2e
endif
	@echo "ci-local: every container-backed CI job passed"
