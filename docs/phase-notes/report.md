# report — phase notes

## 2026-10-17 — IMPLEMENTATION_PHASES P2.3

`latch/report/locales/en.yaml` has the copy for `vic.rent_increase.covid_suspension`: `scope`
and title/body/next_action for all five outcomes. The breach body renders `{notice_date:date}`
(the rule's only param) and says, without a legal conclusion, that a temporary law stopped notices
of rent increases from 29 March 2020 to 27 March 2021; the banned-phrase test passes.
`test_english_templates_cover_all_current_message_keys` now lists the rule and also asserts each
rule's `scope`; `tests/architecture/test_pack_messages_and_covid_window.py` checks the same
against the committed pack, so a new rule without copy fails CI.

Known gap for P7.1: the rule's `act_version` is 90 (the Act in force on 2020-03-29, the date
s 535 backdates Part 16 to) and s 539 only appears in v092, so the citation excerpt shows
"Section text is unavailable" for this rule until the citation lookup is fixed.
`_meta.review_status` is still `pending_human_review` (P7.4).

## 2026-10-18 — IMPLEMENTATION_PHASES P7.1–P7.4 (`docs/plans/phase-7-plan.md`)

**P7.1 citations.** `Composer._citation` no longer requires `SectionText.version_no ==
Citation.act_version` (the boundary version vs. the version the wording first appeared in — they
only agreed by chance). It checks what the port promises: same instrument, same section, interval
covers the anchor date (`_same_provision_on`). Frequency v4 now quotes s 44 after 2022-09-07,
lodgement v5 quotes s 406 after 2026-09-09, and covid_suspension quotes s 539.
**Retrospective provisions**: `latch/report/retrospective.yaml` lists s 539 (in force from
2020-03-29 by s 535, text first printed 2020-04-25). For an anchor in that gap the composer
quotes the inserted text with `citation.label_retrospective` ("as inserted with effect from
29/03/2020"). `tests/architecture/test_report_citations_and_disclosures.py` probes every pack
version on its first/last day and on each day its section is reworded (mutation-checked: putting
the version check back, or emptying the retrospective file, fails it), and checks the
retrospective entry against rulegen's grounded `in_force` window.

**P7.2 disclosures** (locale route, no contract change): `rule.<id>.v<n>.disclosure` for every
version whose evidence has an `exception_outside_lease` (or `narrower_case_conservative`)
resolution — bond.maximum v1/v2 (s 33 order, s 31(2) former residence; v2 also the reg 9 long-form
band behind its `undetermined` answer), v3 (s 33), frequency v4 and notice_period v3 (s 44(4B)
rebates). The line is appended to the rule's item body and listed in `not_checked` (enabled rules
only). The architecture test fails if a new resolution lands without copy.

**P7.3 `zh-Hans`**: `latch.report.served_locale()` (always `en` today, `REPORT_LOCALES`). The
REPORT stage and `GET /v1/reports` compose and cache under it, so no row is ever keyed `zh-Hans`;
a `zh-Hans` request returns the English report from the `en` row
(`test_report_is_cached_per_locale` updated). `Locale` itself is unchanged (contract).

**P7.4 copy**: AI review — "The engine returned/found/marked …" replaced with plain wording in
every breach/compliant/not_applicable body; placeholders unchanged; banned-phrase test passes.
`_meta.review_status: ai_reviewed`, `human_review: pending` (a person still reads it before
launch). The web mock report was regenerated (`web/scripts/generate-report-preview.py`).

## 2026-10-18 — "What was not checked" reasons

Found in a live run: a rule with no version picked (no anchor date supplied, or no version in
force on it) has `enabled=False` in its `RuleResult`, and the composer printed "rule not
enabled" for it — e.g. the COVID rule for a 2026 notice, or the notice rules when no notice
date was given. "Disabled" now means a picked version that is switched off; otherwise the
outcome's reason is shown, and `no_version_in_force` has its own copy
(`scope.reason.no_version_in_force`: "this law was not in force on the date that matters").
Tests: `test_a_rule_with_no_version_picked_is_not_called_disabled`,
`test_a_switched_off_version_is_still_called_disabled`.

## 2026-10-21 — D32 lease facts (synthetic-lease evaluation step 3)
- en.yaml: messages for vic.bond.not_lodged, vic.rent.advance, vic.rent_increase.term_frequency,
  .term_notice; bond.maximum breach body says other security deposits count. AI-written, human
  review pending.
- 2026-10-22: the not_lodged breach body used `{rental_provider:text}`, which no rule version
  declares, so every not_lodged breach crashed the composer (KeyError, found by the 80-lease
  re-run). Reworded. New check: `tests/architecture/test_pack_messages_and_covid_window.py::
  test_every_placeholder_in_rule_copy_is_a_declared_param`.
