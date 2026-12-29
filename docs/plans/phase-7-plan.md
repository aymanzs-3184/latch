# Phase 7 plan — report correctness and disclosures (IMPLEMENTATION_PHASES P7.1–P7.4)

Written 2026-10-18. Plan → implement → verify, one task at a time; the workboard is updated as
each step lands. Workboard rule as in `phase-5-plan.md`: structural issues in the core stack are
resolved here with the reasoning written down; 🧑 markers are not a reason to stop.

## Workboard

| Task | Status | Notes |
|---|---|---|
| P7.1a offline `legal snapshot` (no DB) + s 539 in the snapshot | **done** | `latch/legal/snapshot.py`; offline rows == DB rows (45/45); 46 rows now |
| P7.1b `Composer._citation` compares act/section/date, not version | **done** | `_same_provision_on`; mutation-checked |
| P7.1c retrospective provisions (s 539 before its text existed) | **done** | `latch/report/retrospective.yaml`, `citation.label_retrospective` |
| P7.2 disclosures for `exception_outside_lease` (locale route) | **done** | 5 keys; item body + `not_checked` (enabled rules only) |
| P7.3 no English report cached under `zh-Hans` | **done** | `latch.report.served_locale`; jobs + api cache by it |
| P7.4 copy review + `_meta.review_status` | **done** (AI) | `ai_reviewed`, `human_review: pending` |

Verified 2026-10-18: `pytest tests/architecture latch/legal latch/report latch/api latch/jobs`
343 passed (Postgres up); ruff, ruff format, mypy on changed files, `lint-imports` clean.

## P7.1 — citation version bug

### Findings

- `Composer._citation` rejects a resolved section unless `section.version_no == citation.act_version`.
  `act_version` is the version in force at the **rule's boundary**; `SectionText.version_no` is
  the version where the **section's wording first appeared** (`first_ver` of its interval). They
  only agree by coincidence. s 44: wording intervals start at v055/v086/v098/v101/v111, so
  `notice_period` v3 (act_version 111) happens to match, but `frequency` v4 (act_version 98)
  quotes nothing from 2022-09-07 (s 44 reworded at v101) and covid_suspension (act_version 90)
  never matches s 539 (first wording v092).
  s 406 reworded at v114, so `bond.lodgement` v5 (act_version 98) quotes nothing from 2026-09-09.
- The resolver already answers "the section as it stood on `on`" (act, section, interval covering
  `on`). The only checks that matter are: same instrument, same section, interval covers the
  anchor date. That is what the port promises, so the composer keeps those three checks (a
  resolver that returns something else is still refused) and drops the version equality.
- The committed `sections_snapshot.jsonl` has s 3, 31, 405, 406, 44 only. **s 539 is missing**, so
  the COVID rule never quotes even after the fix. The snapshot is built from Postgres, which is not
  always available; rulegen already parses the same DOCX files offline with the same parser. Add
  `python -m latch.legal snapshot --offline` that builds the rows from `data/legal/raw` (the
  DOCX files, through `extract_sections`, optionally reading rulegen's per-version cache keyed by
  the file's sha256) and `build_intervals` — the same code `ingest` + `derive` run, so the rows
  are identical. Regenerate the snapshot with every section the pack cites (31, 44, 406, 539)
  plus the existing 3 and 405. A test checks the offline rows for the existing sections equal the
  committed DB-built rows (byte-for-byte agreement of the two paths).

### Retrospective provisions (s 539)

s 535 (inserted in v092, commenced 2020-04-25): Part 16 "has effect and is taken always to have
had effect on and after 29 March 2020". So for a notice dated 2020-03-29 … 2020-04-24 the law in
force (by deeming) is s 539, but its text first exists in the corpus from 2020-04-25. The honest
report is: quote s 539 as inserted, labelled "as inserted with effect from 29 March 2020", not
"Section text is unavailable" and not "as in force on <anchor>" (which would claim a published
version that did not exist).

Decision: a report-owned data file `latch/report/retrospective.yaml` lists such provisions
(`act_id`, `section_id`, `in_force_from`, `text_from`, and the grounding sentence). When the
resolver has nothing on the anchor date and the anchor falls in `[in_force_from, text_from)`, the
composer resolves on `text_from` and labels it with `citation.label_retrospective`. A test checks
every entry against the rule pack's evidence (`resolutions.in_force.grounding` must contain the
same date and section), so the file cannot drift from what rulegen grounded.

### Tests
- frequency v4 with anchor 2024-03-01 resolves s 44 v101 text through the snapshot resolver.
- bond.lodgement v5 with anchor 2026-10-01 resolves s 406 v114.
- covid_suspension: anchor 2020-06-01 → s 539 v092 text, normal label; anchor 2020-04-01 →
  s 539 text, retrospective label; anchor 2021-06-01 (after repeal) → unavailable.
- the existing "wrong instrument / section / date is not quoted" cases still refuse; the
  `version_no` case flips to "quoted".

## P7.2 — disclosures (locale route)

`exception_outside_lease` resolutions in the current pack (from `rulegen/out/evidence`):
`bond.maximum` v1/v2 (s 33 VCAT order; s 31(2) former principal residence), v3 (s 33 order);
`rent_increase.frequency` v4 and `notice_period` v3 (s 44(4B) social-housing rebate changes).
No `narrower_case_conservative` remains (P5.1 replaced it with `modelled`); bond.maximum v2's
`undetermined` band (reg 9 long-form lease) also deserves a line because the generic
`insufficient_data` copy says "information is missing", which is not why.

Design: locale key `rule.<rule_id>.v<version>.disclosure` (a short sentence). The composer adds
it (1) to `not_checked` as `<scope> — <disclosure>` whenever a result with that rule version is
present, and (2) to the end of the body of a report item for that rule. No contract change.
Test (architecture): every `exception_outside_lease` / `narrower_case_conservative` resolution in
the committed evidence has a disclosure key; unit tests for the two placements.

## P7.3 — `zh-Hans`

Removing `zh-Hans` from `Locale` is a contract change (two approvals, web types, OpenAPI). The
non-contract fix: `latch.report.served_locale(requested) -> Locale` (always `en` today). The
REPORT stage and `GET /v1/reports` compose and cache under the served locale, so a `zh-Hans`
request is answered from the English cache row and no row keyed `zh-Hans` is ever written.
Update `test_report_is_cached_per_locale` (composer called once; no `zh-Hans` row).

## P7.4 — copy review

AI review against `report.md`'s rules (no legal conclusion, plain words, banned phrases, every
placeholder typed): replace "The engine returned …" (jargon for a renter) with plain wording,
keep every placeholder. Set `_meta.review_status: ai_reviewed`, `reviewer` naming the model and
"not a person or lawyer", `review_date: 2026-10-18`, `human_review: pending`. Regenerate the web
mock report (`scripts/generate-report-preview.py`).

## Done when

`make test-report`, the architecture tests, `latch/legal` tests, the api/jobs report tests (DB),
ruff + mypy on changed files pass; `docs/phase-notes/report.md` and `legal.md` have handovers.
