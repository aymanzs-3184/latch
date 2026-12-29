# Windows locale prevents Alembic from reading its config

From: web (risk presentation audit)  
To: db / shared configuration maintainers  
Date: 2026-10-21

## Reproduction

On this Chinese Windows machine with CPython 3.12.7 and locked Alembic 1.20.0,
run the following from the repo root using the installed test environment:

    .venv/Scripts/python.exe -m pytest tests/architecture/test_alembic_config.py -q

All three cases fail with UnicodeDecodeError: cp936/gbk cannot decode byte 0x94.
Alembic's compat.read_config_parser explicitly reads encoding="locale", so setting
PYTHONUTF8=1 does not resolve it. The first comment of alembic.ini contains an em dash
encoded in UTF-8. This is independent of risk UI changes; no database is needed to
reproduce it. Dependencies and a writable pytest temp folder are already configured
on the auditing machine.

## Proposed minimal fix

Make the first comment ASCII by replacing its em dash with a plain hyphen:

    # Frozen after Phase 0. One Alembic branch (and versions folder) per table partition - see docs/plans/db.md.

No migration, schema or connection setting needs to change. Re-run the three existing
architecture tests under a Chinese Windows locale and the normal CI environment.

alembic.ini is a shared surface under the repository change protocol; this web task
has left it unchanged and records the concrete fix here for its owner.

## Resolution (2026-10-22)

Applied as proposed: the em dash is now a hyphen. Regression test
`tests/architecture/test_alembic_config.py::test_config_is_ascii_for_any_windows_locale`.
