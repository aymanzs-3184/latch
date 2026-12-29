# Request: independent tolerance-band membership for evaluation

**From:** evaluation (P3) · **To:** corpus (P4) · **Date:** 2026-10-17

## Needed input

The evaluation plan requires a separate line for bond cases in `(cap, cap+tolerance]`.
The current manifest has neither that membership nor independent cap/tolerance fields.
P3.2 therefore cannot safely select this subset from the manifest alone.

Please provide an independently generated list of **case IDs** in that band, produced
by the corpus oracle/answer key, for example a small committed JSON sidecar. Use the
independent rule parameters, not the tested engine's computed values. Preserve legal
applicability when selecting the cases. P4 variants should inherit the membership of
their base lease where their ground truth has not changed.

No change to corpus/schema.py or the manifest was made by evaluation. The corpus owner
can choose a sidecar versus an agreed metadata extension; please coordinate the format
before the real batch run.

## Available evaluation interface

`compute_metrics(..., tolerance_band_case_ids=case_ids)` and
`build_report(..., tolerance_band_case_ids=case_ids)` already accept the labels.

- `None`: labels not supplied, report says N/A (not an observed zero).
- `[]`: labels supplied and the evaluated subset is known to contain no band cases.
- IDs must belong to the evaluated subset; the future harness should intersect a full
  membership list with its CI selection.

The report gives both pooled metrics on those cases and a bond-maximum-specific
false-flag rate. It deliberately never identifies the band using engine outputs:
a broken cap/tolerance must not be able to hide the cases used to detect its regression.
