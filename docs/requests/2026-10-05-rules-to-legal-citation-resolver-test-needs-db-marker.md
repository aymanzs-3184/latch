# Request: `test_citation_resolver` needs Postgres but isn't marked `db` (rules → legal)

**From:** rules (bundle A) · **To:** legal (bundle B) · **Date:** 2026-10-05 · **Priority:** low

## What we need
`latch/legal/tests/test_stub_contract.py::test_citation_resolver` now builds the real
`SqlCitationResolver` (default `use_snapshot=False`), which connects to Postgres. Please add
`@pytest.mark.db`, or build it with `LegalSettings(use_snapshot=True)` so it needs no DB.

## Why
With Docker stopped, `pytest -m "not db"` (the quick loop, and CI jobs without a DB) fails
with `ConnectionRefusedError: [WinError 1225]` from this one test. Everything else
deselects cleanly.

## Also fixed already (FYI)
While applying I-001 (contract 1.1.0) we changed the same test's
`Citation(..., pending_review=True)` to `verification="pending"`, since `pending_review` is
no longer a constructor field. That's in your file: please keep it when you next edit.

## Meanwhile
Run the full suite with Docker up.

## Resolved (2026-10-17)
`latch/legal/tests/test_stub_contract.py::test_citation_resolver` now carries `@pytest.mark.db`, so `pytest -m "not db"` deselects it with Docker stopped. The `verification="pending"` change was kept.
