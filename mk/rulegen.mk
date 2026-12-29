# mk/rulegen.mk — owned by bundle B (rule generator).
#
# `rulegen` is an offline build tool: it generates latch/rules/pack/*.yaml from the
# legislation and never ships in the production image. `rulegen-acquire` and
# `rulegen-snapshot` touch the network (and `rulegen` / `rulegen-extract-b` call a model when a
# key is set); everything else runs from data/legal/raw, the committed cassettes and the
# committed snapshots, which is what makes a re-run byte-identical (V13).
.PHONY: test-rulegen rulegen-acquire rulegen-record rulegen rulegen-extract-b rulegen-snapshot \
        rulegen-verify rulegen-verify-full rulegen-independent rulegen-report

test-rulegen: ; $(PY) pytest -q rulegen $(PYTEST_ARGS)

rulegen-acquire: ## discover + download instrument versions into data/legal/raw/ (ONLINE)
	$(PY) python -m rulegen acquire $(ACQUIRE_ARGS)

rulegen-record: ## route A via a Claude Code session -> rulegen/cassettes/ (see record_session.py)
	$(PY) python -m rulegen record

rulegen-extract-b: ## route B (LangExtract; needs GEMINI_API_KEY or OPENAI_API_KEY) -> cassettes/b/
	$(PY) python -m rulegen extract-b

rulegen-snapshot: ## route C: dated guidance snapshots, honouring robots.txt Visit-time (ONLINE)
	$(PY) python -m rulegen snapshot

rulegen: ## discover -> extract A+B -> compile (2 passes) -> verify -> report + LEGAL_REVIEW.md
	$(PY) python -m rulegen all $(RULEGEN_ARGS)

rulegen-verify: ## CI-safe: V1, V8, V11, V12, V14 on the COMMITTED pack (no legislation download)
	$(PY) python -m rulegen verify --pack-only

rulegen-verify-full: ## everything incl. V13 re-render; needs data/legal/raw (rulegen-acquire)
	$(PY) python -m rulegen verify

rulegen-independent: ## rulegen/out/independent_params.yaml from routes B + C (the oracle's key)
	$(PY) python -m rulegen independent

rulegen-report: ## rulegen/out/report.md + the generated block of docs/LEGAL_REVIEW.md
	$(PY) python -m rulegen report
