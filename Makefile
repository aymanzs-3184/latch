# Makefile — frozen after Phase 0. Add targets in mk/<folder>.mk.
ifeq ($(OS),Windows_NT)
SHELL := bash.exe
else
SHELL := /bin/bash
endif
.DEFAULT_GOAL := help
UV ?= uv
PY := $(UV) run
include mk/*.mk

.PHONY: help setup dev-up dev-down migrate migration check lint types imports test e2e-stub
help: ; @grep -hE '^[a-zA-Z0-9_-]+:[^#]*## ' $(MAKEFILE_LIST) | sed 's/:.*## /\t/'
setup:     ## install everything
	$(UV) sync --all-groups && (cd web && pnpm install)
dev-up:    ## start postgres+minio
	docker compose up -d --wait db minio   # --wait fails on one-shot containers,
	docker compose run --rm minio-init      # so the bucket setup runs separately
dev-down:  ; docker compose down
migrate:   ## apply every migration branch
	$(PY) alembic upgrade heads
migration: ## make migration SCOPE=legal MSG="..."
	@test -n "$(SCOPE)" && test -n "$(MSG)" || (echo "SCOPE and MSG required"; exit 2)
	LATCH_MIGRATION_SCOPE=$(SCOPE) $(PY) alembic revision --autogenerate \
	  --head=$(SCOPE)@head --version-path=latch/db/migrations/versions/$(SCOPE) -m "$(MSG)"
lint:      ; $(PY) ruff check . && $(PY) ruff format --check .
types:     ; $(PY) mypy latch tests corpus
imports:   ; $(PY) lint-imports
test:      ; $(PY) pytest -q
check: lint types imports test ## everything CI runs except eval
e2e-stub:  ## upload→report through stubs
	$(PY) pytest -q tests/integration/test_e2e_stub.py -m "db"
