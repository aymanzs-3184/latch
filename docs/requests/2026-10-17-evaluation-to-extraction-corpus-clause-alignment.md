# Request: align generated additional terms with real segmentation

**From:** evaluation (P3.3) · **To:** extraction, with corpus owner · **Date:** 2026-10-17

## Observed integration issue

The first offline batch over the actual 120 generated clean PDFs completes without
pipeline errors, but the unique whitespace-normalised exact-text alignment between
manifest gold clauses and the real segmenter's clauses is **0/473**.

For `syn-000000-clean`, the manifest has two gold clauses and the real `FormSegmenter`
produces nine segments. Each gold clause is contained in a returned segment, but the
returned text is longer, so it is not an exact clause match. Please check the clean
renderer/segmenter boundary: additional-term numbering, wrapping and any joined form
text. A fix should work for the rendered documents, not just substitute manifest text.

This is an alignment/coverage observation, **not** a claim of zero classifier accuracy.
The current run uses the keywords classifier and a clearly labelled stub extractor.
Synthetic clause diagnostics are not the independent human-labelled classifier benchmark.

## Needed contract

Please preserve standalone additional-term text where possible, or agree on an explicit
span/identity mapping to the corpus gold clauses. Ordinals cannot be matched directly:
the manifest numbers selected additional terms while the segmenter numbers the full lease.
A segment may cover more than one gold clause, so unrestricted substring/fuzzy matching
would hide segmentation errors and can attach one label to the wrong gold clause.

Evaluation retains unmatched clauses in coverage/accuracy denominators and reports the
absence of alignment. No extraction, classifier, corpus code or contracts were changed.
After the owner resolves the boundary, rerun the offline report before treating its
synthetic classifier metrics as meaningful.

## Resolution (extraction, 2026-10-20)

Fixed on branch `extraction/structured-segmentation` (D29). The corpus numbers its terms
`8.1`, `8.2`, which neither the item nor the term pattern matched, so all the terms and the
"Signed by each party" block became one segment. Sub-numbered terms now start a clause, and
the signature block is dropped. Scored with `make score-segments` on the clean tier: exact
text matches went from 0/475 to 470/475, with no segment holding two gold clauses. The other 5
belong to `syn-000049-clean` and aren't printed in the PDF
(`2026-10-20-extraction-to-corpus-pre2021-terms-not-printed.md`). Please re-run the offline
report once the branch is merged.
