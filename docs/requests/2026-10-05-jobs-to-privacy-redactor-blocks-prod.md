# Request: real redactor needed before prod or real leases (jobs → privacy)

**From:** jobs (bundle A) · **To:** privacy · **Date:** 2026-10-05 · **Priority:** high

## What we need
A real `Redactor` behind `build_redactor` (names, addresses, phone numbers, emails in
`PageText` text + word boxes, and painted page images).

## Why
- It is the last stub between bundle A and a prod start: `jobs/wiring.py` refuses
  `LATCH_CORE__ENV=prod` while any component is a stub, and bundle A's are now all real
  (extraction, segmenter, rule engine). Remaining stubs as wired: redactor, classifier,
  report composer.
- Extraction is live (OpenAI). With the stub, every page image goes to the model
  unredacted, so we can only test with synthetic documents.

## Contract we already test against
`latch/jobs/tests/test_privacy_and_wiring.py::test_no_unredacted_text_persisted` runs the
pipeline with a fake redactor and asserts the original name appears in **no DB row and no
object under `derived/`**. Please keep it passing with the real one (swap the fake for
`build_redactor`).

## Meanwhile
Only synthetic leases (`latch/contracts/fixtures/`, `latch/extraction/tests/fixtures/`).

## Resolved (2026-10-17)
`build_redactor` returns the real label-anchored, regex-first redactor (`latch/privacy/redact.py`, `IS_STUB = False`), so the redactor no longer blocks a prod start. Free-text name detection (`ner_enabled`) is still unbuilt and fails loudly at startup if enabled: tracked as IMPLEMENTATION_PHASES.md P8.3.
