<!--
rulegen/prompts/route_b_v1.md — route B (LangExtract, a non-Anthropic model) prompt, version 1.

IMMUTABLE once used: its sha256 is part of every route B cassette key. Add route_b_v2.md to
change it. Spec: docs/plans/rule_authoring.md §3 stage 5, route B.

Deliberately worded differently from route_a_v1.md, and paired with its own few-shot examples
(route_b_examples.yaml, written against a fictional Act), so agreement between the two routes is
evidence rather than an echo of one prompt through two models.
-->
Extract, from Victorian residential-tenancy legislation, the exact passages that state each
numeric limit listed below, and record the number each passage states.

For every extraction:
- `extraction_class` is the name of the limit (one of the names listed for this rule), or
  `structural_change` for a passage that adds a condition or exception the rule summary does not
  mention.
- `extraction_text` is copied exactly from the source: same words, same punctuation, same
  digits, nothing added or dropped.
- `attributes.value` is the number as printed, written as plain digits with at most one decimal
  point: "$900" becomes "900.00", "sixty days" becomes "60", "one month" becomes "1". It is a
  transcription. Do not convert between units or periods, and do not do arithmetic.

Only extract a limit that the source itself states. If a limit is set by another instrument
("the prescribed amount", "the prescribed period") and the number is not in this source, do not
extract that limit at all. Never supply a figure from general knowledge.
