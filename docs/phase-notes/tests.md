# tests / CI — phase notes

## 2026-10-17 — IMPLEMENTATION_PHASES P1 (D22) and the alembic path fix

**P1.1 (person): not done.** A GitLab runner with the Docker executor, tagged `docker`, has to
be requested from Monash IT or registered on a team machine. Nothing in the repo can do that.

**P1.2 (prepared, switched off).** `.gitlab-ci.yml` (shared surface, two approvals): every job
that needs containers extends `.docker_runner` — tag `docker`, and `rules:` that make it
automatic and blocking when the project CI/CD variable `LATCH_DOCKER_RUNNER=1` is set, manual
and `allow_failure` otherwise (today's D20 behaviour). Jobs: `types` (back, with
`--cache-dir .mypy-cache` cached per branch and `timeout: 20 minutes`), `db`, `migrations`,
`integration`, `web` (now Node 22, because `pnpm test` uses `--experimental-strip-types`, and
runs `pnpm test`), and new `web-e2e` (`pnpm e2e` on the mock build in
`mcr.microsoft.com/playwright:v1.63.0-noble`, artifacts on failure). Recorded as D22.
**To finish P1.2 once the runner exists:** set `LATCH_DOCKER_RUNNER=1` in Settings > CI/CD >
Variables and check an MR pipeline runs every job green. The YAML parses (PyYAML) but has not
been through GitLab's CI lint, which needs the project's API.

**P1.3 (done).** `make ci-local` (`mk/tests.mk`) runs, in CI's order: `make dev-up`, `types`,
`pytest -m "db and not slow"`, `migrations-check`, `test-integration`, the `web` checks and
`pnpm e2e` (`SKIP_E2E=1` to leave it out; `PLAYWRIGHT_CHANNEL=msedge` on Windows if the bundled
Chromium is missing). `scripts/git-hooks/pre-push` is an opt-in hook running
`make dev-up check e2e-stub`; enable per clone with `git config core.hooksPath scripts/git-hooks`
(nothing installs it for you; skip once with `git push --no-verify` or `LATCH_SKIP_PRE_PUSH=1`).

**alembic.ini (shared surface, two approvals).** `version_locations` is now one path per line
with `path_separator = newline`. With `space`, a checkout under a folder with a space in its path
(this one: `.../FIT3195 Final/DTE203`) split `%(here)s` and every migration command, and so every
`db` test, failed with "Can't locate revision 'evaluation_0001'". Regression test:
`tests/architecture/test_alembic_config.py` (copies the ini into a folder with a space; seen to
fail before the fix).

**New architecture tests (P2).** `test_pack_messages_and_covid_window.py`: every rule in the
committed pack has English copy (`required_message_keys` + `scope`), and the COVID window is
covered by exactly one rule (2020-06-01 → breach from `covid_suspension`, `not_assessed` from both
s 44 rules; first/last/outside days). `test_rule_dates_match_act_versions.py` now also accepts an
`effective_from` that the rule's own evidence grounds as its in-force window's first day (D23).

Environment notes: the venv lacked `rank-bm25` (retrieval group), so 8 retrieval tests failed
for that reason only; `uv sync --inexact --group retrieval --frozen` added it.

## 2026-10-18 — tests never read `.env`

`latch/testing/db.py` (the plugin the root conftest loads) sets `Settings.model_config
["env_file"] = None` in `pytest_configure`. Before, a developer `.env` that runs the app for
real (live extraction, llm classifier) reached every `Settings()` in the suite: stub-contract
tests got the live extractor and DB tests that drain the queue would have called the model.
Explicit `_env_file=` still wins. Test: `latch/config/tests/test_settings.py::
test_tests_never_read_a_dotenv`.

## 2026-10-22 — verification pass over the new features (comparison, D28-D32, risk levels)

Everything run on this Windows machine against the live Docker stack (Postgres, MinIO, Gotenberg).
- Python: ruff check/format, import-linter (3 kept) clean; mypy clean on repo code (errors only in
  the gitignored external-test harness). Offline pytest per package: 1,878 passed, 0 failed
  (`latch/legal` alone takes ~13 min). DB tests incl. `e2e-stub`: 86 passed. `clauses_0002` applied.
- Web: typecheck, lint, 35 unit tests; mock build + 15 browser tests; live build + 8 live tests
  (real comparisons) against both the standalone (8765) and the integrated API (8000).
- Live stack (claude-cli extraction/classifier via env overrides; `.env` unchanged): PDF and .docx
  leases upload -> review -> report -> delete. Bond maximum, RTBA lodgement and the new
  `term_notice` rule fire as expected; concern-specific wording (D30) shows; duration fields reach
  the review step. Comparison over PDF/.docx/photo/scan, identical files, 403/413/415/422 paths.
- Fixes: `alembic.ini` first comment made ASCII (request 2026-10-21-web-to-db-alembic-windows-
  encoding) + regression test `test_config_is_ascii_for_any_windows_locale`.
  `web/scripts/live-smoke.mjs`: alerts are read only inside `<main>` (Next's route announcer is a
  `role=alert` that reads each new page heading, so "Taking a closer look" after the review step
  was taken for an error); `.docx` accepted; the advertised `--answers k=v,...` now types values
  into the review step (needed when a lease prints no agreement date).
- Open (not code defects): the current-law versions `vic.rent_increase.term_frequency.v5` (V6
  inconclusive only), `vic.rent.advance.v4` and `term_notice.v4` (V5 failed: route B read nothing)
  stay disabled, so those checks show "rule not enabled". They need a non-Anthropic route B/C
  re-run or, for term_frequency.v5 only, a D19 sign-off by a team member.
  Comparison segments clauses with the extraction segmenter, which needs ascending list numbers:
  an updated lease that moves clauses but keeps their old numbers merges them into neighbours.
