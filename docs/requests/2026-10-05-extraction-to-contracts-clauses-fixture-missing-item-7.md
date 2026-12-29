# Request: `clauses.json` fixture is missing Form 1 item 7 (extraction → contracts)

**From:** extraction (bundle A) · **To:** contracts (shared surface, two approvals)
· **Date:** 2026-10-05 · **Priority:** low

## What we need
Add the item 7 clause to `latch/contracts/fixtures/clauses.json` (and renumber the two
additional-terms clauses to c0007/c0008), so the fixture matches `pages.json`.

## Why
`pages.json` (and `lease_sample.pdf`) has the line
`7. Urgent repairs: contact the rental provider on 03 9000 0000`, but `clauses.json` jumps
from item 6 (c0005) to the additional terms (c0006). The real segmenter (E8) emits item 7,
so the two fixtures disagree. Consumers (classifier, report) testing against the fixture
never see a clause the real pipeline produces.

Suggested clause (redacted like the others; the phone number is the rental provider's):
`{"clause_id": "c0006", "ordinal": 6, "item_ref": "7", "section": "standard", "page": 1,
"text": "Urgent repairs: contact the rental provider on [PHONE_1]", ...}`. The bbox
comes from the words on that line in `pages.json`.

## Meanwhile
`latch/extraction/tests/test_segment.py::test_golden_matches_fixture_where_they_overlap`
compares only the clauses both have.

## Resolved (2026-10-17)
`clauses.json` now has item 7 as `c0006` ("Urgent repairs: contact the rental provider on
[PHONE_1]", bbox from `pages.json`), and the two additional terms are `c0007`/`c0008`. The
fixtures that name those clauses moved with them: `labels.json` (new `repairs`/`ok` label for
c0006), `determination_breach.json` and `report_en.json` (`clause:c0007`), and the web mock
`web/src/mocks/fixtures/report_en.json` (regenerated). `test_segment.py` now checks the
segmenter's output against the whole fixture (`test_golden_matches_fixture`); the overlap
workaround is gone. Contract-fixture change: needs the two approvals before merge.
