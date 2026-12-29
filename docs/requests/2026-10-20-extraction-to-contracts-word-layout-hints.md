# Request: layout hints on `Word` (contract 1.3.0)

**From:** extraction · **To:** contracts (shared surface, two approvals) · **Date:** 2026-10-20
**Status:** applied on branch `extraction/structured-segmentation`, waiting for approvals

## Why

The synthetic-lease evaluation (20 Oct, 80 leases) found that the segmenter is the main
cause of missed issues and confusing reports. 5 of 5 never-classified issues were dropped
by it, 17 issues were "found" inside one clause holding the whole lease, and 52 of 120
bundle-1 flags were bare headings. The segmenter guesses clause boundaries from line gaps
and number patterns, but the files already carry the real boundaries:

- A Word lease: every term is its own paragraph. Converted with PDF/UA on, the PDF is
  tagged and each paragraph is a structure element.
- A PDF lease: clause headings are bold (Arial-Bold vs ArialMT in bundle 1).

`Segmenter.segment()` only receives `PageText`, and `text_layer` (which can see fonts and
tags) can't pass them on without a contract field.

## Change (additive, minor bump 1.2.0 → 1.3.0)

```python
class Word(BaseModel):
    ...
    bold: bool = False             # set in a bold font (PDF text layer only)
    paragraph: int | None = None   # same id = same paragraph in a tagged PDF's structure
                                   # tree; unique within a document, across pages
```

Defaults mean "unknown", which is what OCR and untagged PDFs give. Nothing has to change
for anyone else:

- **privacy** (`redact.py`): a placeholder `Word` now keeps `paragraph` from the first
  covered word and `bold` if every covered word was bold (same branch). The segmenter also
  ignores placeholders when deciding a line is bold, so older redacted pages still work.
- **db** (`repo.save_pages` / `load_pages`) stores words with `model_dump` and reads them
  with `model_validate`, so the new keys round-trip. Rows saved before this change load
  with the defaults.
- `pages.json` fixture regenerated (each word gains `"bold": false, "paragraph": null`).
- Not in `latch/api/openapi.json` (`Word` isn't part of the HTTP API).
