# Two-file comparison — 2026-10-22

Scope agreed in the team discussion: a separate Compare page; users upload old and updated
leases together. Accounts, saved history, automatic version dating and billing are later work.

The new `latch/comparison/` composition package owns frozen comparison-only HTTP models, the
pure alignment/diff engine, local embedding inference, bounded request handling and a
standalone development app. It reuses extraction's reader/segmenter without changing them.
The existing rule/classifier/retention flows and frozen core contracts remain unchanged.

Integration surfaces for this assigned feature: one router registration in `latch/api/main.py`,
regenerated OpenAPI/TypeScript types, the web Compare page/client/navigation and an optional
standalone comparison proxy. No shared settings/schema, dependency lock, migrations, root
Makefile or rule policy changes. Comparison usage and limits: `latch/comparison/README.md`.

Acceptance: actual two-file upload and local semantic matching; all input text available for
review; exact changes preserved; no forced uncertain matching; no legal conclusions; no
document persistence; no login dependency; clear cancellation/errors; mobile/desktop and
existing report checks pass.
