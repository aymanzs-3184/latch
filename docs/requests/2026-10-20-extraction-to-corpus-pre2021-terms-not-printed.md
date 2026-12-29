# Request: pre-2021 corpus lease lists terms it doesn't print

**From:** extraction · **To:** corpus · **Date:** 2026-10-20

Found while scoring the new segmenter against `corpus/manifest.jsonl`
(`python -m latch.extraction.score_segments corpus/manifest.jsonl --root corpus/out`).

`syn-000049-clean` (template `builtin-pre2021`) has 8 entries in `clauses`, but
`syn-000049-clean.pdf` prints only 3 additional terms (8.1–8.3). The other 5 are not
anywhere on the page:

- "The tenant is responsible for connecting electricity and gas accounts."
- "Replacement keys can be ordered from the agent at the locksmith's price."
- "There is no administration charge for paying rent by bank transfer."
- "Garden beds are to be kept tidy and watered in summer."
- "The landlord may increase the rent whenever they choose during the agreement."

Every other clean lease prints all of its manifest clauses (470 of 470 now segment
exactly). Please either print every selected term (perhaps the pre-2021 template drops
terms that don't fit on the page) or list only the printed ones in the manifest. As it
stands, evaluation counts 5 clauses as missed that no segmenter can find.
