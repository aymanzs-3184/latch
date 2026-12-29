# Checking the labels in `test-clauses.jsonl`

70 real clauses from public leases and regulator pages (the source of each is in `notes`).
This is the **test set** for the clause classifier: it is only used to measure the keyword,
NLI and hybrid classifiers. Nothing trains on it.

Current annotation snapshot (2026-10-18): all 70 records have `author: "Fubin"` and
`human_verified: true`, following Fubin's explicit confirmation and approval to adopt
the labels. This records the approved annotation snapshot; it does not establish
independent blind annotation or second-annotator agreement. Preserve the snapshot before
model tuning or final scoring. Public source references remain in `notes`.

## To make it a human-checked test set (about 15-20 minutes, split between people)

The current records have already been confirmed. The following procedure applies to
new unverified records or a separately arranged independent review.

For each row:
- Read the clause. Fix `category` or `risk` if you disagree, **before looking at any classifier
  output**:
  - `category`: what the clause is mainly about. One of `bond`, `rent_increase`, `repairs`,
    `entry`, `fees`, `break_lease`, `other`. An early-leaving payment is `break_lease`; keeping
    or deducting bond is `bond`; any other charge (cleaning, fees, water) is `fees`.
  - `risk`: `review` if a renter should ask about it before signing, otherwise `ok`.
    This is NOT "is this illegal". Ask "would I want to query this before I sign?"
- Set `author` to your initials and `human_verified` to `true`.

Leave `text` and `notes` as they are. Don't change a label after seeing what a classifier said.

Some clauses are not Victorian (NSW leases, NZ examples). That's fine: the test is whether the
classifier recognises the *kind* of clause, not whether it is legal in Victoria.

## Second opinion (optional, for the report)

Someone else labels about 15 rows **without looking** at the first labels, and fills
`secondary_author`, `secondary_category` and `secondary_risk`. The comparison then reports how
often two people agree, which is about the best a model can be expected to do.

## Then

```
python -m latch.classifier.compare_zero_shot latch/classifier/data/public/test-clauses.jsonl --split test
```

Only `--split test` goes in the report; `--split dev` is the half the patterns were tuned on.

## The training file (`train-clauses.jsonl`, optional)

199 more real clauses (student accommodation rules and QLD's standard form), used only to
**train** the embeddings model. Their labels were drafted by the llm classifier
(`author: "llm-draft"`). Checking them the same way (fix, set initials, `human_verified: true`)
makes the trained model learn from people instead of from GPT. It never touches the test file.
