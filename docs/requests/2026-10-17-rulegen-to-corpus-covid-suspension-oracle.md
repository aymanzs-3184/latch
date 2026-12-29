# Request: teach the corpus oracle the COVID-19 rent-increase suspension rule (rulegen → corpus)

**From:** rulegen (bundle B) · **To:** corpus (bundle D) · **Date:** 2026-10-17 · **Priority:** medium · **Status:** done 2026-10-19 (D27)

## What we need
Add `vic.rent_increase.covid_suspension` to `corpus/oracle.py` `RULES`, anchored on
`notice_date`, with the expected outcome **breach** for any notice dated 2020-03-29 to
2021-03-27 (inclusive) and no expectation outside that window (the engine answers
`not_assessed / no_version_in_force` there). Then regenerate `corpus/manifest.jsonl` (seed 7):
`syn-000049` (notice 2020-04-27) should expect `breach` from the new rule, as well as the
`not_assessed` it already expects from the two s 44 rules.

## Why
IMPLEMENTATION_PHASES P2 added the rule (D23). It is parameter-less: s 539(2) prohibited
giving any notice of a rent increase while Part 16 operated, so there is no value to compare.
`rulegen/out/independent_params.yaml` now lists it by its dates only
(`{version: 1, from: 2020-03-29, to: 2021-03-28}`); `corpus/oracle_params.py` already reads
that file. Until the oracle knows the rule, `make eval` (P3) will not score it.

## Meanwhile
`tests/architecture/test_pack_messages_and_covid_window.py` checks the window against the real
engine and pack (a notice of 2020-06-01 breaches the new rule and is `not_assessed` by the other
two), and the generated golden cases cover its first and last day.

## One edit made in your folder (please review)
`corpus/tests/test_oracle.py::test_pack_versions_are_read_as_data` asserted the real pack holds
exactly the four rules in its `PACK` fixture, so the new rule failed it. To keep `make check`
green the expected set is now `set(PACK) | {"vic.rent_increase.covid_suspension"}` (still an
exact match, with a comment pointing here). Replace it however you prefer when the oracle learns
the rule.

## Done (2026-10-19)
The oracle has the rule (`corpus/oracle.py` `COVID`), the manifest was regenerated, and
`syn-000049` expects `breach` from it; `corpus/inject.py` keeps a breach the lease has as drawn
(`how: as_drawn`), which is what had moved syn-000049's notice out of the window.
