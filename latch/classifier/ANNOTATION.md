# Clause annotation

Risk is a **question-worthiness** label, not a legality label. The classifier can
only suggest `ok` or `review`; the rule engine alone makes legal determinations.

Write original short clauses, then label the topic and whether a renter should ask
about it. Do not copy identifying information from leases. Real donated material
requires consent and a `consent_reference`, and must remain outside Git.

## First annotation

1. Write at least 40 original clauses in each of the seven categories: 280 total.
   Include at least 10 `review` examples per category. Include pre-2021 and
   post-2021 vocabulary in each category. This is a total-data target, not 280 test rows.
2. Topic: use the primary action. An early-ending payment is `break_lease`; an
   ordinary extra charge is `fees`; keeping/deducting bond is `bond`. Split clauses
   with unrelated actions into separate examples. Use `other` for remaining topics.
3. Risk: use `review` for unclear discretion, blanket costs/deductions, unrestricted
   entry or a material additional obligation worth asking about. A conventional,
   clear administrative statement can be `ok`. Do not decide whether it is lawful.
4. Add initials in `author`, a short rationale in `notes`, and set
   `human_verified: true` only after the author actually checks text and labels.
   AI-generated/AI-paraphrased text remains `source: synthetic`, even if reviewed;
   it cannot become validation or test data by changing its source tag.

`annotation-template.jsonl` contains blank slots, not a dataset. Fill `text`, `risk`,
`era`, `author` and `notes`. Keep its category or correct it when the primary action
is different. Era values are the shared contract's `pre_2021`,
`from_2021_03_29`, `from_2025_11_25`; these labels do not certify the law's dates.

## Independent second annotation

A second person labels at least 20% (56 of 280) without seeing the first labels.
Keep the original text and ID, record their category/risk in `secondary_category`
and `secondary_risk`, and their initials in `secondary_author`. Use a separate
copy while labelling, then combine by ID. Do not overwrite disagreements before
computing Cohen's kappa for category and risk. Discuss disagreements afterwards,
record adjudication in notes, and freeze evaluation rows before model tuning.

## Prepare and audit

```
python -m latch.classifier.prepare --input path/to/completed.jsonl --out runs/prepared
```

The command writes an audit plus deterministic train/validation/test JSONL files.
Human rows use the plan's ID-hash 50/25/25 split; exact proportions per label may
vary at small sample sizes and are reported. Synthetic rows are training-only.
Exact and near duplicates are removed with held-out rows taking priority. Never
change IDs to move a difficult row to another split. Pending human rows are excluded.

The audit must be ready before reporting model quality. Check retained counts
after deduplication, both risk labels and all categories in each split. Current
blank slots cannot produce model metrics or establish human agreement. The
era-augmentation callback is ready to accept B's `eras.to_era`; it is not replaced
by guessed legislation or a local rewrite of B's module.

## Next deliverable

The TF-IDF/logistic regression training and evaluation loader are implemented:

```
python -m latch.classifier.train_baseline --input path/to/completed.jsonl --out runs/baseline-01
```

Install the locked classifier-training dependencies first. The command refuses
incomplete human data, preserves split JSONL, searches C on validation, chooses
the validation threshold, and writes actual test metrics/CI and kappa only after
a ready audit. Runtime baseline mode requires a pinned SHA-256 and a local
team-produced joblib artefact; it is evaluation-only and refuses production.
An unset threshold uses the artefact's tuned threshold. Factory defaults remain stub.

Train an encoder on the same fixed splits after the baseline.
Select hyperparameters and the review threshold on validation only. Use test once
for the final comparison, with false-flag rate beside recall and bootstrap intervals.
Do not describe fixture checks or AI examples as accuracy on real rental documents.

Implementation references: [TF-IDF](https://scikit-learn.org/stable/modules/generated/sklearn.feature_extraction.text.TfidfVectorizer.html),
[logistic regression](https://scikit-learn.org/stable/modules/generated/sklearn.linear_model.LogisticRegression.html),
[model persistence](https://scikit-learn.org/stable/model_persistence.html).
