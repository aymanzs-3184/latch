# Decisions

Append-only. Never edit an existing entry — supersede it with a new `D<n>` that
references the old one. Status is `proposed` until ratified at the Phase 0 meeting.

## D1 — Migrations: one Alembic branch per partition (Option C)
Status: proposed · Folders: db, all
Each table partition (`core`, `legal`, `clauses`, `evaluation`) has its own labelled
Alembic branch and versions folder. `alembic upgrade heads` applies all of them, so two
people generating migrations on the same day never create a "two heads" conflict.
See `docs/plans/db.md`.

## D2 — Settings are split per package, not per person
Status: proposed · Folders: config
`latch/config/<package>.py` per package, composed once in `latch/config/__init__.py`.
People are not yet assigned; per-package is equally conflict-free.

## D3 — Three contract files added to the architecture
Status: proposed · Folders: contracts, api, web, report, privacy
`contracts/http.py` (API DTOs so web and api proceed independently),
`contracts/report.py` (`Report`), `contracts/audit.py` (`AuditEvent`). `Timeline` gains
an optional `increase_effective_date` (an event date, not an anchor).

## D4 — The six extracted fields
Status: proposed · Folders: extraction, rules, contracts
`rent_amount`, `rent_period`, `bond_amount`, `agreement_date`, `start_date`, `end_date`.
The model reads what is printed; conversion to weekly rent is rule-engine code
(`latch/rules/derive.py`).

## D5 — MVP rule ids are placeholders pending legal review
Status: proposed · Folders: rules, legal
The four MVP rule ids in `rules.md` are placeholders until legal review confirms scope.
All legal values ship as `PENDING_LEGAL_REVIEW`.

## D6 — Bounding boxes come from the text layer, never the model
Status: proposed · Folders: extraction
The verbatim cross-check that finds a value also locates it. VLMs are poor at coordinates.

## D7 — `effective_to` is exclusive everywhere
Status: proposed · Folders: rules, legal, db
Applies to rule versions, act versions and section intervals (`[from, to)`).

## D8 — Engine evaluation mode
Status: proposed · Folders: rules, evaluation
The engine has an evaluation mode that evaluates disabled (uncertified) rules so the
harness can measure them. Production mode never surfaces them (enforced by the
`Determination` validator).

## D9 — Same-origin API via Next.js rewrites
Status: proposed · Folders: web, api
The web app proxies `/api/*` to the API so the case cookie is first-party
(Safari blocks third-party cookies). No CORS middleware on the API.

## D10 — "BM25" wording
Status: proposed · Folders: retrieval
Postgres `ts_rank_cd` is not BM25. Either say "Postgres full-text ranking" or compute
BM25 in Python.

## D11 — Raw uploads exist in object storage before redaction
Status: proposed · Folders: privacy, api
The original file lives under a `raw/` prefix with a 24 h lifecycle rule; only redacted
text is persisted in Postgres. Public material must say this rather than "before
anything is persisted".

## D12 — Audit rows beyond 7 years are out of MVP scope
Status: proposed · Folders: privacy, db
`audit_events` is append-only (DB trigger). Retention beyond
`privacy.audit_retention_days` will be a TRUNCATE-by-partition job, not built for the MVP.

## D13 — Local object store image: `pgsty/minio` instead of `minio/minio`
Status: proposed · Folders: all (docker-compose.yml, CI)
MinIO stopped publishing `minio/minio` and `minio/mc` to Docker Hub (and quay.io now needs
auth), so the pinned image in `_foundation.md` F3 no longer pulls. `docker-compose.yml` and
CI use `pgsty/minio:RELEASE.2026-08-04T00-00-00Z`, a community-maintained build of the same
server that also ships `mc`. Same CLI, same S3 API, same env vars. Production uses AWS S3.

## D14 — Extraction provider is OpenAI, not Anthropic
Status: proposed · Folders: extraction, evaluation, privacy
`docs/plans/extraction.md` specifies an Anthropic client. The team's API key is OpenAI, so
`latch/extraction/vlm/openai_client.py` (Chat Completions, strict Structured Outputs,
plain `httpx`, no new dependency) is the live client, pinned to a dated snapshot
(`LATCH_EXTRACTION__MODEL_ID`). `settings.extraction.provider` defaults to `"openai"`;
`"anthropic"` raises `NotImplementedError` until someone writes that client. Cassettes
recorded from now on hold OpenAI responses, so changing provider means re-recording them
and a full eval run. Page images go to OpenAI: until the real redactor lands, synthetic
documents only.

## D15 — `require_certified` defaults to false
Status: proposed · Folders: rules, rulegen, legal
A rule whose every check passed in `rulegen` (`machine_verified`) may be enabled in
production without a lawyer's `certified_by`. `settings.rules.require_certified=true`
turns that off (prod then needs `certified_by` on every enabled rule). Pending values can
never be enabled, in any env (loader check 7). Condition: the report must label a
`machine_verified` citation as checked automatically, not reviewed by a lawyer
(`B-workaround/INTEGRATION.md` I-005, open with report).

## D16 — GitLab CI is the CI of record
Status: proposed · Folders: all (.gitlab-ci.yml, .github, tests)
The repo is on git.infotech.monash.edu, which never runs `.github/workflows/`. `.gitlab-ci.yml`
ports `ci.yml` job for job (same Make targets). Services are reached by hostname
(`postgres:5432`, `minio:9000`), so `latch/testing/db.py` lets `db` tests reach the hosts
in `LATCH_TEST_DATABASE_URL` and `LATCH_CORE__OBJECT_STORE_ENDPOINT` as well as loopback.
Needs a runner with the Docker executor. `.github/` stays as reference until the team
decides to delete it; a change to one should be mirrored in the other.

## D17 — One check per uploaded document
Status: proposed · Folders: api, web
`POST /v1/documents/{id}/checks` succeeds once per document: the first request atomically
moves it `awaiting_upload → uploaded` and only that request queues a job. A second or
simultaneous request gets 409 `already_processed`. A check costs about $0.40 of model
calls and the same file gives the same answer, so to try again the student uploads again.
Web: disable the button after the first click and treat 409 `already_processed` as
"already running", not as an error.

## D18 — rulegen route A may run on OpenAI
Status: proposed · Folders: rulegen, rules, legal
The team has an OpenAI key and no Anthropic key (I-012), so route A has an `OpenAIClient`
(`rulegen/extract_a.py`, Chat Completions + strict Structured Outputs, same prompt and schema),
pinned to `gpt-5.5-2026-04-23` and chosen with `LATCH_RULEGEN_ROUTE_A_PROVIDER=openai`. The
default provider stays Anthropic. Routes A and B must be different companies for V5 to mean
anything: route B stays Gemini (its cassettes), and `Pipeline.run_all` refuses to run when both
routes are the same company. Changing route A's model re-reads the law from scratch; cassettes
record the model, so the evidence files say which model read each value.

## D19 — A team member's sign-off can switch a rule on
Status: proposed · Folders: rulegen, rules, report, tests
Besides `machine_verified` (every automatic check passed), a rule version can be enabled by a
person's sign-off in `rulegen/certifications.yaml`, applied by the generator (the pack stays
generated; nobody edits a rule file). The sign-off names the exact values confirmed and stops
applying if a later run reads anything else. It waives inconclusive checks, a
`structural_change` flag and flagged neighbouring sections (the reviewer records why); it never
waives a failed check or a pack-level failure. Values become `certified` and the rule carries
`certified_by`, so `require_certified=true` accepts it. In this project a sign-off is by a team
member, not a lawyer, so the report says "checked by a member of the Latch team, not by a
lawyer" (`citation.certified`). `tests/architecture/test_enable_gate.py` accepts inconclusive
checks only on a signed-off rule. Supersedes the "every check passed" line of `tests.md` for
signed-off rules.

## D20 — CI no longer runs mypy
Status: proposed · Folders: github, all
The `types` job is removed from `.gitlab-ci.yml` (and `.github/workflows/ci.yml`): mypy kept
crashing (INTERNAL ERROR) on the shared GitLab runner while `mypy latch tests corpus` passed locally, and fixing the CI environment was costing more
time than the check was worth. `make types` and `make check` still run mypy, and
"`mypy --strict` clean" in CLAUDE.md is still the standard, but CI no longer enforces it.
Run `make types` locally before opening a PR. `types` is no longer a required check.
The FIT3195 runner turned out to be a shell executor, which ignores `image:` and `services:`,
so there is no Postgres, MinIO or Node in CI. `db`, `migrations`, `integration` and `web`
are therefore manual jobs (they don't block an MR), and `architecture` skips its `db` tests.
Run those locally against `make dev-up`: `uv run pytest -m db`, `make migrations-check`,
`make test-architecture`, `make test-integration`, and `pnpm typecheck && pnpm lint &&
pnpm build` in `web/`. Make them automatic again if we get a Docker-executor runner.

## D21 — Recorded legal resolutions; an independent second copy for V7
Status: proposed · Folders: rulegen, rules, tests, corpus, report
Rules blocked only by things a reading can settle are no longer left off by default. Each one is
settled by a recorded legal resolution in `rulegen/targets.yaml` (`rulegen/resolutions.py`), with
the interpretive principle and a reason, copied into every affected evidence file under
`resolutions` together with who resolved it:
- `structural_resolutions` match each structural quote to a treatment (`modelled`,
  `separate_obligation`, `exception_outside_lease`, `narrower_case_conservative`, `displaced`). A
  structural flag stops blocking only when every one of its quotes is matched.
- `displaced_periods` cut a window out of a rule where another provision governs (lex specialis).
  The first use is the COVID-19 suspension of rent increases (RTA s 539, 2020-03-29 →
  2021-03-28), where both rent-increase rules now have no version in force (`not_assessed`).
  A bound may be a date the law states verbatim (s 535's retrospective "29 March 2020"); V8, the
  pack-only verify and `tests/architecture` accept such a date only with its grounding passage.
- `split_at` adds a version boundary where meaning changed but the value did not (2019-04-03,
  reg 9 of the 2019 Regulations).
- `acknowledged` neighbouring provisions now carry reasons.
V7 (second copy of the text) falls back to an independent raw-XML read of the authorised DOCX
(zipfile + lxml, no python-docx, no style rules) when no hand-saved AustLII copy exists. That
catches what V7 is for (our parser dropping or merging text) but not an error in the authorised
file itself. Saved AustLII copies still take precedence. Route A's vote now takes the majority
quote among the samples that agree on the value, and V10's premise puts a qualified subsection
("Subsection (1) does not apply …") in front of the qualifying one. With these, 13 of 15 rule
versions are enabled as `machine_verified` (D15). The 2026-10-17 resolutions were made by AI
analysis of the statutory text, not by a person or a lawyer; the report's wording for
`machine_verified` ("not reviewed by a lawyer") stays accurate. Supersedes nothing; D15 and D19
are unchanged.

## D22 — Container-backed CI jobs switch on with one variable; `make ci-local` meanwhile
Status: proposed · Folders: github, tests, web, all
Every CI job that needs containers (`types`, `db`, `migrations`, `integration`, `web`, and the
new `web-e2e`) extends `.docker_runner` in `.gitlab-ci.yml`: it is tagged `docker` and is
manual and non-blocking (as D20) **unless** the project CI/CD variable `LATCH_DOCKER_RUNNER=1`
is set, in which case it runs automatically and must pass. Set the variable only after a
Docker-executor runner tagged `docker` is registered for the project (IMPLEMENTATION_PHASES
P1.1, a person's job); no YAML change is needed then. `types` (mypy) is back, with
`--cache-dir .mypy-cache` cached per branch and a 20-minute `timeout`, so the D20 crash on the
shell runner can't recur there and a hang can't hold up an MR. `web` moves to Node 22 (the
`pnpm test` scripts need `--experimental-strip-types`) and runs `pnpm test`; `web-e2e` runs
`pnpm e2e` (the mock build) in `mcr.microsoft.com/playwright:v1.63.0-noble`, matching
`@playwright/test` 1.63.0. Until the runner exists, `make ci-local` (`mk/tests.mk`) runs all
of these against `make dev-up`, and `scripts/pre-push` is an opt-in hook running
`make check e2e-stub`. Also: `alembic.ini` lists `version_locations` one per line with
`path_separator = newline`, because `space` broke every migration command in a checkout whose
path contains a space (regression test `tests/architecture/test_alembic_config.py`).
Supersedes the "manual" part of D20 once the variable is set; D20's reasoning is unchanged.

## D23 — The COVID-19 rent-increase suspension is a parameter-less rule of its own
Status: proposed · Folders: rulegen, rules, report, corpus, tests
`vic.rent_increase.covid_suspension` (RTA s 539, Part 16) covers the window D21 cut out of the
two s 44 rules: version 1 is in force for notices dated 2020-03-29 to 2021-03-27 (`effective_to`
2021-03-28), anchored on `notice_date`, with no inputs and `breach_when: "True"`, because
s 539(2) prohibited giving a notice of a proposed rent increase at all. Its start is the date
s 535 states ("taken always to have had effect on and after 29 March 2020"), not a commencement
date: rulegen's new `in_force` window records it with grounding passages that are checked
verbatim against the Act, and V8, the pack-only verify and `tests/architecture` accept the date
only with them (the same rule as D21's displaced bounds). The rule has no value to read, so no
model reads it: rulegen supports `params: {}` (value checks `not_applicable`; the gate is V8,
V12 and V14 over the interval) and enables it as `machine_verified`. Not modelled: s 539(1)
on its own (an increase noticed before the window but taking effect inside it). Report copy:
`rule.vic.rent_increase.covid_suspension.*` in `latch/report/locales/en.yaml`. The corpus
oracle does not know the rule yet (request 2026-10-17-rulegen-to-corpus-covid-suspension-oracle).
The interpretation was AI analysis of the statutory text, like D21, not a person's or a lawyer's.

## D24 — Scan, photo and prescribed-form corpus tiers; OCR text for the recall gate
Status: proposed · Folders: corpus, evaluation, privacy, extraction
The corpus has three tiers of the same 120 leases (`manifest.jsonl`, 360 records, clean block
first and byte-identical to before): **scan** and **photo** are image-only PDFs made by
`corpus/degrade.py` (seeded OpenCV degradations; `field_boxes` moved with the same matrix; a
thumb over a field → `occluded_fields`). Their text layer for privacy's recall test is what the
production `TextLayer` (tesseract) reads, written by `python -m latch.evaluation.sidecars`, not
the layout's exact text. The same leases are also rendered on the **prescribed forms** (Form 1
of RTR 2021 v001/v005, RTR 2019 v002) through docxtpl and LibreOffice (`corpus/forms.py`,
`Dockerfile.corpus`) into `manifest_forms.jsonl`. Because legislation.vic.gov.au grants no open
licence, the form templates and rendered form leases stay local (gitignored), like
`data/legal/raw`; only code, notes and manifests are committed (`corpus/templates/TEMPLATES.md`).
The scan tier failed the 99 % redaction-recall gate on first contact (98.85 %); the redactor now
accepts ";" after a role label, OCR-misread "date of birth" triggers, and propagates a labelled
full name to its unlabelled repeats (scan 99.89 %). `locate` no longer counts a bare whole
number that is a list number, postcode or placeholder number as the printed money value.
Settled by AI analysis; not reviewed by a person.

## D25 — `vic.bond.maximum` 2011-2021: reg 9 modelled as "undetermined"; new readers
Status: proposed · Folders: rulegen, rules, corpus
Reg 9 of the RT Regulations 2019 ($760 for a fixed term of more than 5 years **in the long-term
standard form**) is modelled, replacing D21's `narrower_case_conservative`: a param
`long_lease_threshold` read only where reg 9 is a source (`targets.yaml` `only_with`, so every
other interval's request and cassette is unchanged), a derived fact `fixed_term_over_5_years`,
and a new optional engine expression `undetermined_when` → `insufficient_data` / `undetermined`
for a 5-year-plus lease with weekly rent between the two thresholds, where the answer turns on a
form the six fields cannot show. Never a breach there, never "does not apply". New readings:
route A for the two 2019 intervals by `claude-opus-5-5` through the `claude` CLI (three fresh,
tool-less, non-persisted calls, recorded as `claude-cli:claude-opus-5-5`), because the open
models available on CPU (qwen2.5 7B, gemma3 12B, phi4 14B) did not fill the slots; route B for
the four 2011-2021 bond intervals by `gemma3:12b` (Google) on a local Ollama through
LangExtract, with raw spans now kept in route B cassettes and an alignment that ignores layout
(whitespace, line-opening paragraph numbers) but no word or digit. Replay takes comma-separated
model lists; independence (V5) is checked per interval by company. Settled by AI analysis; not
reviewed by a person or a lawyer.

## D26 — Privacy: overseas model processing is disclosed; addresses redacted; NER available
Status: proposed · Folders: privacy, jobs, web, corpus
**APP 8**: Latch does not claim that lease data stays in Australia. The default model endpoints
(OpenAI for extraction and the `llm` classifier; Anthropic for the `claude-cli` provider) process
outside Australia, and they receive redacted text and painted page images, so `docs/PRIVACY.md`
§6 and the upload page say that the model provider may process the redacted pages outside
Australia. To keep that statement true if the copy ever changes,
`privacy.overseas_model_processing` (`disclosed` default | `forbidden`) and
`privacy.in_region_model_hosts` exist: with `forbidden`, `jobs/wiring.build_deps` refuses to start
in prod unless every model host that would receive document data is listed
(`latch/privacy/residency.py`). Moving in-region (e.g. an Australian-region Bedrock or Azure
OpenAI endpoint) is configuration plus a provider agreement a person must sign; that remains open.
**`redact_addresses` defaults to true**: the premises address is not one of the six fields and no
rule reads it, and it is the most identifying string left on a page that goes overseas. Labels now
include the premises ("Address:", "Address of the rented premises", "Premises address", OCR
variants), a label ending its line takes an address on the next line, and a labelled address is
redacted where it repeats. Corpus address recall: clean 100 % (120/120), scan 100 % (114/114),
photo 92.6 % (ungated); PII recall unchanged; no lease field lost.
**NER**: `privacy.ner_enabled` now builds a Presidio + spaCy `en_core_web_sm` person detector
(`latch/privacy/ner.py`, deps in the `privacy` group) with filters for lease words, streets,
suburbs and firms, plus the first names of labelled people. On the corpus with free-text names
injected in additional terms: recall 92.6 % (889/960), precision 98.4 % (427/434), no lease field
lost. Recommended on in prod; the code default stays off so tests and dev start fast. Settled by
AI analysis; not reviewed by a person.


## D27 — Conflict policy for instruments that differ in form but share a subject; bond.maximum v2 on
Status: proposed · Folders: rulegen, corpus
When two instruments are built differently but deal with the same matter (an Act section and a
regulation, two sections, two Parts), rulegen's resolutions reconcile them the way Australian
courts do, in a fixed order, stopping at the first step that settles it (written out in the
`rulegen/targets.yaml` principles block): (1) hierarchy — the Act prevails and a regulation
operates only within the power and scope it is given; (2) harmonious construction — read them so
both operate, deciding which is leading and which subordinate (Project Blue Sky (1998) 194 CLR
355 at [69]-[70]); (3) generalia specialibus non derogant — the specific provision governs its
class, the general one the rest (Commissioner of Police v Eaton [2013] HCA 2); (4) lex posterior
only for a conflict 1-3 cannot reconcile, implied repeal not lightly found (Ferdinands v
Commissioner for Public Employment (2006) 225 CLR 130); (5) purpose (IOLA s 35(a)) and the
renter-protective reading as a tie-breaker; (6) when the fact deciding which provision governs is
not on the lease, the rule answers `undetermined` instead of choosing. s 109 of the Constitution
does not arise (all instruments are Victorian). Applied to `vic.bond.maximum` 2019-04-03 →
2021-03-29: s 31(3)(a) ($350) and reg 9 RTR 2019 ($760, made "for the purposes of section
31(3)(b)") do not conflict — reg 9 is valid, specific to a 5-year-plus fixed term in the long-term
standard form, and $350 stays the threshold for every other agreement; the form decides the band
between them (D25's `undetermined_when`). With that, v2 is enabled as `machine_verified`
(16/16 versions). What unblocked it: route B was given an independently worded description of
`long_lease_threshold` (`extract_b.PARAM_NOTES_B`, in the prompt and the cassette key only where
the param is asked, so every other request is unchanged) and re-read both 2019 intervals with
`gemma3:12b` on Colab through the authenticated tunnel (`docs/notes/colab-model-server.md` §5):
both read $760 from reg 9 verbatim (V5 against route A's `claude-cli:claude-opus-5-5`); V10 has a
claim for the param and its premise now puts s 31(3) in front of a regulation filling "section
31(3)(b)" (one paragraph of the subsection); V5 compares values as decimals and route B writes
each number in one spelling per unit ("1.00" months → "1"); s 31(2)(c), quoted on its own, is
resolved as the same `exception_outside_lease` as s 31(2)(a). The independent key gains $760 for
2019-2021, so `corpus/manifest.jsonl` was regenerated; the corpus injector now leaves a lease that already breaches one rule as drawn (`how: as_drawn`), which keeps syn-000049's s 539 breach. Settled by AI analysis; not reviewed by a
person or a lawyer.

## D28 — Word (.docx) uploads, converted to PDF by a Gotenberg container
Status: proposed · Folders: contracts, extraction, api, web, deploy
Students can upload one `.docx` lease as well as a PDF or photos. The browser sends it as-is
(no client-side conversion: no browser library lays out Word reliably). The worker posts it to a
`gotenberg/gotenberg` container (LibreOffice behind HTTP; `latch/extraction/convert.py`,
`extraction.docx_converter_url`, `extraction.docx_convert_timeout_s` default 60 s) and reads the
returned PDF exactly like an uploaded one, so it gets a real text layer and nothing downstream
changes. A container rather than LibreOffice in the worker: no one installs LibreOffice, the app
image stays small, and the untrusted file is parsed away from the worker's credentials. The
uploaded .docx bytes stay the cassette key (`DocumentRef.sha256`). A file that isn't a zip, that
LibreOffice can't convert, or that times out is `UnreadableDocument("corrupt_docx")` →
`unreadable_document`. Gotenberg unreachable (or 502/503/504) is `ConverterUnavailable`, a
deployment fault: not in `ERROR_MAP`, so the job retries then fails as `internal`, never blaming
the student's file. Legacy `.doc` and macro-enabled `.docm` are not accepted. Settled by AI
analysis; not reviewed by a person.

## D29 — Clause boundaries come from the document's own structure (tagged PDF, bold headings)
Status: proposed · Folders: contracts, extraction
The segmenter no longer guesses clause boundaries from line gaps alone. `Word` carries two
optional hints (contract 1.3.0): `bold` (from the PDF font name) and `paragraph` (from a tagged
PDF's structure tree). For a Word upload, `convert.py` asks Gotenberg for PDF/UA output, which
makes LibreOffice tag every Word paragraph; `text_layer` reads the tags with pdfplumber, so the
worker still never parses the .docx itself (D28's isolation holds). Loose text is cut at, in
order: list numbers, bold headings (a heading keeps the paragraph under it), source paragraphs,
then vertical gaps and "Label: value" lines. A lease counts as a Form 1 only when its first
numbered headings before "Additional terms" read like Form 1 items; otherwise nothing is dropped
as preamble. Motivated by the 20 Oct synthetic-lease evaluation (segmenter defects S1-S6); on the
corpus clean tier exact clause matches went from 0/475 to 470/475 (the other 5 aren't printed,
see `docs/requests/2026-10-20-extraction-to-corpus-pre2021-terms-not-printed.md`). Not yet scored
on the 80 external leases or the 375 bundle-1 gold clauses. Settled by AI analysis; not reviewed
by a person.

## D30 — A review flag says why: closed concern codes on `ClauseLabel`
Status: proposed · Folders: contracts, classifier, rules, report, db
A clause flagged `review` now carries an optional `concern` (contract 1.4.0): one of 24 closed
codes (`advance_rent`, `rights_waiver`, `lockout`, `exit_cleaning`, ...), started from bundle 1's
`issue_catalog` in the external synthetic test set. It is a sensor label like `risk`: it names
what the clause does, never whether that is lawful, and only the rules can still say BREACH.
`rules/review.py` turns a concern into its own message key (`clause.concern.<code>.review`) and a
severity (HIGH for lockout, rights waiver, non-refundable bond, entry without notice and
discrimination; MEDIUM for money and duties; LOW for house rules), which only orders the report.
No concern (keyword or ONNX classifiers, older labels, or the model's "none") keeps the
category's wording. The llm classifier's prompt becomes `classify_v2`, which also adds Victorian
counter-examples (24 hours' entry notice, a bare bond line, a restated law, a lone heading are
ok). Stored as a nullable text column (`clauses_0002`), not a Postgres enum, so the list can grow.
Motivated by the 20 Oct evaluation (finding C2: 30% of flags read only "A clause worth asking
about"). Retrieval of Act sections into the prompt (the other half of the evaluation's step 2)
is not part of this decision. Settled by AI analysis; not reviewed by a person.

## D31 — No Act retrieval in the classifier prompt for now; a stronger keyword fallback instead
Status: proposed · Folders: classifier, report, retrieval
The 20 Oct evaluation's step 2 also suggested putting 2-3 retrieved Act sections into the
classifier prompt, so that lawful terms are not flagged. We are not doing that yet. With
`classify_v2` (D30), its two examples (D06's 24 hours' entry notice, L026's high-rent bond) are
no longer flagged, and only 3 extra flags remain in bundles 1-2, all genuine questions. Bundle 3's
55 extras are, per the evaluation, mostly real one-sided terms. Retrieval would also need the
`legal_chunks` index built (it is empty), a database and embedding model behind the classifier,
and, per `docs/plans/retrieval.md`, a verification layer that does not exist yet. Revisit if
false flags on lawful terms come back. Instead, following the evaluation's fix 4, the keyword
tagger (the fallback when the model call fails) gets patterns for the terms it missed. It found
19/172 of the external issues before and 113/172 after (those patterns were written from these
leases, so this number is optimistic). It flags 0 of the 1,010 clauses `classify_v2` called ok,
and the public test clauses are unchanged (17/32 reviews found, 1/38 false flags). When any label
comes from the keyword tagger (its `model_id` starts with `keywords`), the report adds a
"reduced mode" line to `not_checked`. Settled by AI analysis; not reviewed by a person.

## D32 — Lease facts: the extractor reads printed terms, new rules judge them
Status: proposed · Folders: contracts, extraction, rules, rulegen, jobs, api, report, web, evaluation
Step 3 of the 20 Oct synthetic-lease evaluation (its priorities 3-5): checks that need a value
the lease prints but the six core fields do not hold. The model stays a sensor (CLAUDE.md rule):
it copies the printed text, `latch/extraction/normalise.py` turns it into a canonical value, and
new rules in the pack decide.
- Contract 1.5.0 adds ten optional `FieldName`s: `other_security_amount` (sum of every deposit
  besides the bond), `advance_rent_amount` / `advance_rent_period`, `bond_paid_date`,
  `bond_lodged_date`, `bond_lodgement` (`lodged` / `not_lodged`), `notice_date`,
  `increase_effective_date`, `increase_interval`, `increase_notice`; a new `FieldKind.DURATION`
  ("6 weeks", "1 month"). An extraction may omit them (read as absent at confidence 1.0), so
  saved pre-1.5 extractions and the eval cassettes still load. The gate is unchanged: below 0.85
  they go to the student like any field.
- Prompt `extract_v2` asks for them and is the default; the recorded eval cassettes are
  `extract_v1` and stay pinned to it (`evaluation/record.py: RECORDED_PROMPT_VERSION`).
- Rules gain `inputs.stated` (the rule tests a lease term; if the lease states none of these the
  answer is `not_applicable` / `not_stated`) and `inputs.optional` (read if present, never
  required).
- New rules: `vic.bond.not_lodged` (s 405/406; parameter-less), `vic.rent.advance` (s 40, s 41;
  1 month, 2 weeks for weekly rent, s 40(2) threshold borrowed from s 31),
  `vic.rent_increase.term_frequency` and `.term_notice` (s 44(4A), s 44(1), anchored on the
  assessment date: the law any increase under the term must meet; s 27). `vic.bond.maximum`
  now tests the bond plus other security deposits (s 3 defines bond as any amount paid as
  security).
- Conversions are pinned in `latch/rules/derive.py` (DERIVE_VERSION 2): a month is 52/12 weeks
  for rent, 365/12 days for notice; 52 weeks is less than 12 months.
- Printed event dates (notice, increase, bond paid/lodged) fill the timeline when the student
  gave none; the student's date always wins.
Known limits: only the first `max_pages_to_model` (6) pages reach the model, so a term on a later
page of a long Form 1 is missed; a student-typed RTBA receipt date does not clear
`vic.bond.not_lodged` (it tests the term, not what happened). Settled by AI analysis; not
reviewed by a person or a lawyer.

## D33 — Docling is not adopted as a segmenter

Step 4 of the synthetic-lease follow-up: Docling 2.141.0 (layout-heron, fast TableFormer, no OCR,
CPU) was scored beside `FormSegmenter` on the same gold sets as D29. Gold clause cut exactly
(allowing its heading in front):
- bundle 1, 375 gold clauses: FormSegmenter 375, Docling 367 (8 missing);
- corpus clean tier, 475 gold clauses: FormSegmenter 470, Docling 47. Docling joins the
  numbered terms into blocks: 110 of its segments hold two or more gold clauses.
- bundles 2/3, expected issue in a clean clause of its own: 23/28 and 80/81 vs 23/28 and 81/81.
Docling also takes about 2 s per PDF page set on CPU (FormSegmenter: milliseconds) and needs
torch plus about 300 MB of models, with its own torch/transformers pins. Its one win (reading
.docx directly, no Gotenberg) is already covered by D29's tagged-PDF paragraphs. Revisit only
for photos and scans, where it would still need OCR first. The comparison scripts are not in
the repo (they read the external test zip). Settled by measurement; not reviewed by a person.

## D34 — Compare runs the ordinary lease check on both versions and reports the risk change
Status: proposed · Folders: comparison, api, web
Requested after the two-file comparison shipped: the updated lease gets the same report as a
single check, and the student is told whether the update is a good or bad change and how much
risk it averts. `/compare` (option on by default, privacy copy updated) starts an ordinary check
for each file in one case; `GET /v1/comparisons/risk` returns both reports plus each report item
classified as removed / added / reduced / increased / remaining / unclear, a direction
(improved / worsened / mixed / unchanged) and removed/added counts by severity. The model stays a
sensor: the classification only compares outcomes the rule engine and classifier already
produced. A rule item is credited only when the rule assessed the other version (compliant or
not applicable); missing data or a disabled rule makes it `unclear`. Flagged clauses are
matched with the comparison's clause alignment, and unchanged wording is never credited to the
update (classifier variation). The old version is checked too because "risk averted" needs a
baseline; each comparison therefore costs two checks. The review step is answered inline
(`ReviewForm`, shared with `/review`). Nothing new is stored beyond the two ordinary checks.
Settled by AI analysis; not reviewed by a person.
