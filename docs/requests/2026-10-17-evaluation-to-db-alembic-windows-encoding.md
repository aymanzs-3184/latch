# Request: make Alembic configuration readable on Windows GBK

**From:** evaluation (bundle D) · **To:** db/configuration owner · **Date:** 2026-10-17

## Observed failure

While validating P3.1 against master `920515e`, the three existing tests in
`tests/architecture/test_alembic_config.py` fail with `UnicodeDecodeError` on Windows
with a GBK locale. They fail before checking migration locations or heads.

Reproduce from the repository root (project dependencies installed):

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/architecture/test_alembic_config.py -q
```

`alembic.util.compat.read_config_parser` calls
`ConfigParser.read(..., encoding="locale")`. The Unicode text in `alembic.ini` cannot
be decoded by GBK (observed byte 0x94 at position 87). Python UTF-8 mode alone does
not override the explicit `locale` encoding. The tests do not import evaluation.

## Requested resolution

Please make the checked-in migration configuration readable in this supported Windows
environment while preserving the P0 fix for paths containing spaces. An ASCII-only INI
is one possible solution. `alembic.ini` is shared, so its approval protocol still applies.

## Scope and acceptance

Neither `alembic.ini` nor these architecture tests were changed by P3.1. Please verify
all three tests on Windows, including the `with a space` location test. This prevents
the full project checks from going green locally; P3.1's in-process runner does not
use a database or migration configuration and its tests pass independently.

## Verified minimal candidate (2026-10-17)

The only non-ASCII character in the current INI is the em dash in its first-line
comment. Replacing that `—` with the ASCII `-` leaves every configuration setting
unchanged. Candidate first line:

```ini
# Frozen after Phase 0. One Alembic branch (and versions folder) per table partition - see docs/plans/db.md.
```

Verified under the same Windows CP936 environment using an ignored temporary copy of
the candidate INI, the unchanged architecture test file and unchanged migration files:
**3 passed**, including the folder-with-spaces test and all four migration heads.
The original configuration still reproduces all 3 decoding failures. Python UTF-8
mode and a process-local `LC_CTYPE` change did not resolve the explicit locale read.

A local ready-to-review patch is at `.cache/alembic-ascii-fix.patch`. The actual
`alembic.ini`, architecture tests and migration sources remain untouched. Applying
the shared-file fix still follows the repository's two-approval change protocol.
