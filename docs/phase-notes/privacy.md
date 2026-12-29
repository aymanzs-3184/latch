# phase-notes/privacy.md — handover

## Phase 3 (2026-10-03) — the real redactor, painter, strict audit and purge are live

P1–P6 complete. `build_redactor` now returns `RuleBasedRedactor` (the Phase 0 stub is gone),
`SqlAuditSink` validates every payload against a strict per-event schema, and `purge_due`
actually purges. `make e2e-stub` passes with all of it wired in.

The thing to check if you want one number: on the stand-in corpus (48 cases, 412 injected
PII strings) **recall is 100 % on `clean` and `scan`, and all six lease fields survive** —
see "Read this before quoting that number" below.

### What exists

| File | What |
|---|---|
| `patterns.py` | label lexicon (both eras, from `latch.legal.eras`), identifier regexes, the money/date guard patterns |
| `redact.py` | `RuleBasedRedactor`: layout → detect → guard → resolve overlaps → replace |
| `placeholders.py` | `[PERSON_1]`-style numbering, stable within one document, in memory only |
| `paint.py` | black boxes on the page PNGs; re-encoded, so no upload metadata survives; deterministic |
| `retention.py` | deadlines and per-tick cutoffs from `PrivacySettings` (pure) |
| `purge.py` | `purge_document`, `purge_due` (+ `purge_due_at` for tests) and its three queries |
| `scrub.py` | `sentry_before_send`, `ScrubFilter` |
| `latch/db/audit.py` | `SCHEMAS` for the five event types, `validate_payload`, `SqlAuditSink` |
| `docs/PRIVACY.md` | what is collected, where, how long, who processes it, and the two caveats |

### Things that will bite you if you don't know them

1. **A name is only found next to a label.** "Renter's name: X", "Witness: X", "Account
   name: X", and the pre-2021 forms. A name in free prose ("Alex may keep a cat") is *not*
   redacted. `ner_enabled=True` fails at startup on purpose: no NER backend is installed.
2. **Role labels need a colon; name labels don't.** "Renter: X" is a label, "the renter
   must…" is prose. "Renter's name" with the value on the *next line* works (the form's cell
   layout) but only when that line is nothing but a name.
3. **Money and non-DOB dates are never redacted**, even inside a detection — they are cut out
   of it. If you add a detector, it inherits this guard automatically.
4. **`layout()` reproduces `PageText.text` exactly** by reading the line breaks off the text
   itself, not by re-deriving them from boxes. If the extraction folder ever changes its
   joining rule, `TestRejoin` fails before `locate.py`'s verbatim check silently does.
5. **Audit schemas reject unknown keys.** Adding a field to an audit event means adding it to
   `latch/db/audit.py` first. They already accept everything today's producers send, plus the
   optional richer determination fields from `privacy.md`.
6. **`paint` is imported lazily** inside `RuleBasedRedactor.paint`, so the API process (which
   imports `latch.privacy` for purge) never needs Pillow.

### Read this before quoting that number

The stand-in corpus (`B-workaround/data/corpus/`) was written by the same author as the
redactor. Its labels follow the prescribed forms and vary on purpose, but it is a floor
check, not an independent measurement. `latch/privacy/tests/test_recall.py` reads whatever
`Settings().evaluation.manifest_path` names and needs a `<doc>.pages.json` per case; it will
run unchanged on D's corpus once that exists (I-013). That is the number for the deck.

### Open items for other folders (all in `B-workaround/INTEGRATION.md`)

- **I-014 (A)** — `latch/db/tests/test_repo.py` sends a purge payload the strict schema
  rejects; one-line patch provided. It is the only failure the strict schemas cause.
- **I-015 (A)** — api and jobs do not install `ScrubFilter` / `sentry_before_send` yet.
- **I-010 (shared)** — Pillow in the `privacy` group.
- **I-013 (D)** — the real manifest plus a text layer per case.
- **Team decision** — the VLM provider default (`api.openai.com`) processes outside
  Australia: APP 8. Choose an in-region endpoint or qualify the claim (`docs/PRIVACY.md` §6).
- **Team decision** — `redact_addresses` (still `false`).

## 2026-10-17 — OCR text from the corpus scan tier (IMPLEMENTATION_PHASES P4.2)

The first real OCR'd tier failed the recall gate on scans: **98.85 %** (10 of 873 strings
leaked). Cause, read off the leaked lines (fake PII, synthetic corpus):
1. tesseract reads a colon as a semicolon: "Name; Alex Example", "Rental provider; Jo Citizen".
2. "Date of birth" misread: "Date of pirth", "pate of birth".
3. OCR reads the form's two columns separately, so "Name:" and the name land on different lines;
   the same name is labelled properly elsewhere (signature block) but was only redacted there.

Fixes (each with a test in `test_redact.py::TestOcrText` that fails on the old code):
- `ROLE_LABEL_RE` accepts `:` or `;` (`patterns.py`). Prose after a semicolon is lower-case, so
  `_names` still finds nothing there (tested).
- `DOB_TRIGGER_RE` also matches `\w?ate o[fl] \w?irth`.
- **Propagation** (`redact.py`): pass 1 collects every name a label introduces anywhere in the
  document (memory only, two words or more); pass 2 redacts every other occurrence of it,
  case-insensitive, on word boundaries. One-word names are not propagated ("Rose" vs "a rose bed").

Recall now: clean 100 % (1052/1052), **scan 99.89 % (872/873)**, photo 98.9 % (796/805, not gated);
no lease field lost. `test_recall.py` records `redaction_recall_<tier>` per tier.

## 2026-10-18 — IMPLEMENTATION_PHASES P8 (D26, `docs/plans/phase-8-plan.md`)

**P8.1 APP 8 — qualified claim + guard.** `latch/privacy/residency.py`: `model_endpoints(s)` lists
every host that receives document-derived data (extraction in live/record; `claude-cli` counts as
`api.anthropic.com`; the `llm` classifier when it has a key and is not offline);
`residency_problems(s)` is empty under `overseas_model_processing="disclosed"` (default) and lists
unlisted hosts under `"forbidden"`. `jobs/wiring.build_deps` refuses prod on any problem. The
upload page now says the provider may process redacted pages outside Australia
(`web/tests/privacy-copy.test.mjs` fails if that disappears or a "stays in Australia" claim
appears). PRIVACY.md §5/§6 rewritten.

**P8.2 addresses — on by default.** `ADDRESS_LABEL_RE` covers "Address:"/";", OCR misreads
("adaress:", "Ad@ress:"), "Address of (the) (rented) premises", "Premises address"; label words
never span a line (the scan tier exposed "Premises" + newline + "Address" being read as one label). A label
ending its line takes the next line if `ADDRESS_LINE_RE` says it is an address. Labelled addresses
propagate (3+ words). `corpus/schema.py` has `addresses` (premises); the committed manifest was
annotated from the clean text layers (`python -m corpus.generate --annotate-addresses`), nothing
else changed. Recall: clean 100 % (120/120), scan 100 % (114/114), photo 92.6 % (ungated).

**P8.3 NER.** `privacy` group: `presidio-analyzer`, `spacy` 3.8, `en_core_web_sm` 3.8.0 (URL).
`latch/privacy/ner.py`: `PresidioPersonDetector.find(text)` (one Presidio call per page, score ≥
`ner_min_score` 0.6) → `plausible_names` (split at line breaks; every token a name token; no
party/lease word; a one-word span dropped if the page uses it in lower case outside emails; no
street/business last word; not followed by a state or postcode). `detect(..., person_detector=)`;
`RuleBasedRedactor(person_detector=)`; with a detector the first names of labelled people are
propagated too (`first_names`). `build_redactor` builds it when `ner_enabled` and fails with
"NER backend cannot load" if the group is missing. Corpus (clean+scan, 4 prose terms naming the
renter per case): **recall 92.6 % (889/960), precision 98.4 % (427/434)**, no lease field lost
(`test_ner.py::test_corpus_free_text_name_recall_and_precision`, slow, gate precision ≥ 0.9).

Things that will bite you (new):
- The model takes ~17 s to load, once per process (class-level cache). `ner_enabled` stays off in
  code and `.env.example`; turn it on in the prod environment (D26 recommends it).
- `RuleBasedRedactor()`'s own default is still `redact_addresses=False`; `build_redactor` passes
  the setting (now true). Unit tests that want addresses say so.


## 2026-10-20 — parties blocks with no colon (external test leases)

The external synthetic set (80 leases: Word tables, card layouts) showed names and addresses
that no label reached, because the label had no colon. All of these are new in `redact.py`
(patterns in `patterns.py`), and every one feeds `labelled_names` / `labelled_addresses`, so the
same name is also redacted in prose ("Morgan Ellis lets the premises to Jordan Avery").

- **Table cells.** `Layout` now carries word x positions; `Layout.cells(line)` splits a line at
  gaps wider than `CELL_GAP` (0.04 of page width; word spaces are 0.004-0.02, table columns
  0.08-0.2). A label cell matching `PERSON_CELL_RE` / `ROLE_BELOW_RE` / `ADDRESS_CELL_RE` makes
  the next cell a value: "Tenant | Samantha Cruz", "Property | 27/88 La Trobe St ...".
- **Role then name, no gap:** "Renter Casey Rowan", "Provider and service contact Harper Sloan"
  (`_names_after_roles`). **Name above role:** "Jordan Avery" / "Renter" (`_names_above_roles`).
  A role line is a role (`head`/`sub-` allowed, `provider`, `owner`) plus optionally "and" and
  lower-case words, so neither a table row nor a heading ("Renter obligations") counts.
- **Addresses:** bare "Premises:" / "Property:" labels; "Premises 16 Alderleaf Court, Carnegie VIC
  3163" with no gap when the rest is a whole address (`ADDRESS_FULL_RE`, number to postcode); a
  party's own address after the name's comma or on the line under the name/role (or its last cell).

Results, `redact_addresses` on: external leases PERSON 106 -> 290 spans, ADDRESS 0 -> 142, every
new span checked by hand as a real name/company/address, nothing lost; no redacted value survives
elsewhere in its lease and no "VIC nnnn" line is left. Local corpus (120 clean): identical spans
before and after. Known over-redaction: "Marrick & Co." splits into two PERSON spans at "&".

Note: the local `.env` has `LATCH_PRIVACY__REDACT_ADDRESSES=false`; the default and
`.env.example` are true (D26), so a local run shows addresses unredacted unless you flip it.
