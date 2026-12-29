<!--
rulegen/prompts/secondary_v1.md — route C (official guidance pages) prompt, version 1.

IMMUTABLE once used. Read by route B's model through LangExtract, with route B's few-shot
examples. Spec: docs/plans/rule_authoring.md §3 stage 5, route C.
-->
The source below is a page of official guidance about renting in Victoria, not legislation.
Extract the passages that state each numeric limit listed below *as the law currently stands*,
and record the number each passage states.

For every extraction:
- `extraction_class` is the name of the limit (one of the names listed for this rule).
- `extraction_text` is copied exactly from the page: same words, same punctuation, same digits.
- `attributes.value` is the number as printed, as plain digits with at most one decimal point:
  "$900 a week" becomes "900.00", "90 days" becomes "90", "12 months" becomes "12". Do not
  convert between units or periods, and do not do arithmetic.

Skip passages about rooming houses, caravan parks, site agreements or specialist disability
accommodation, and passages describing the law as it was before a change. If the page does not
state a limit, do not extract it. Never supply a figure from general knowledge.
